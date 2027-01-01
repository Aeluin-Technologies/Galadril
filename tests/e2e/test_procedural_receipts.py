"""Exercise authenticated deadline revisions and a proposed mediation without any external action."""

import asyncio
import json
import os
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import httpx
import pytest
from business_persistence import OpenCase, Writer, open_case
from business_submission import Owner
from clients import UPLOADER_ID, gateway_tls_context
from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_runtime.instances import InstanceRejected
from galadril_plugin_sdk.instances import (
    Assertion,
    Instance,
    InstanceId,
    InstanceSearch,
)
from galadril_plugins.contentieux_administratif.litigation.calendar import (
    Kind,
    Notice,
    schedule,
)
from galadril_plugins.contentieux_administratif.litigation.computation import (
    Regime,
    TeleRecours,
)
from galadril_plugins.contentieux_administratif.litigation.identification import (
    AppearanceCheck,
    PartyRegister,
    fingerprint,
)
from galadril_plugins.contentieux_administratif.litigation.incidents import (
    Acknowledgment,
    Alert,
    Decision,
    Finding,
    Revision,
)
from galadril_plugins.contentieux_administratif.litigation.mediation import (
    Advice,
    Authorization,
)
from galadril_plugins.contentieux_administratif.litigation.monitor import (
    CabinetScope,
    Incoming,
)
from galadril_plugins.contentieux_administratif.litigation.petition import (
    Packet,
    ResearchArchive,
)
from galadril_plugins.contentieux_administratif.litigation.reads import (
    ordered_map,
)
from galadril_plugins.contentieux_administratif.litigation.reminders import (
    Delivery,
    Preferences,
)
from galadril_plugins.contentieux_administratif.litigation.tools import Cabinet
from galadril_plugins.contentieux_administratif.pleadings import (
    Dossier,
    Selection,
    prepare_pleading,
    record_draft,
)
from galadril_plugins.contentieux_administratif.pleadings.prose import (
    ExhibitCheck,
)
from galadril_plugins.contentieux_administratif.research.identities import (
    AddressResult,
    DirectorySpecialist,
    identify,
    persist_reviewed,
)
from galadril_plugins.law.writing import Page
from galadril_scribe.agents import NativeAgentBinding
from galadril_scribe.builtin import SecretPolicy
from galadril_scribe.contracts import Attachment, RunRequest
from galadril_scribe.dependencies import Dependencies
from galadril_scribe.media import StorageMedia
from galadril_scribe.teams import TeamRegistry, WorkflowSkill
from galadril_scribe.workflow_execution import SourceRelease, WorkflowExecutor
from galadril_scribe.workflows import TaskGraph
from gateway_scenario import gateway_scenario
from gateway_scenario import require_nonempty_string_field as string
from official_applications import ApplicationSession, install, official_catalog
from pengolo_library import execute_pengolo_object_mutation, upload_pengolo_file
from pydantic import BaseModel, ConfigDict, JsonValue, SecretStr
from pydantic_ai import Agent
from pydantic_ai.messages import (
    ModelMessage,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai.usage import RunUsage, UsageLimits

from tests.e2e.law_document.pdf_test import compile_pleading, court_copy_text

_PROPOSAL = "Médiation proposée. Répondre sous quinze jours à compter de la notification."
_PRIVATE = "RESERVE913"


class _Review:
    """Supply synthetic answers at the provider boundary and record actual calls."""

    closed = False

    def __init__(self) -> None:
        self.roles: list[str] = []

    async def model(
        self, messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str]:
        mission = info.instructions or ""
        role = mission.partition("Task role: ")[2].split("\n")[0]
        self.roles.append(role)
        assert (
            "# Suivre l’instance pour la partie représentée" in mission
        ) == (role == "suivi-instance")
        names = {tool.name for tool in info.function_tools}
        if self.closed:
            assert names == {"read_task_source"}
        else:
            assert "read_skill_reference" in names
        prompt = "\n".join(
            part.content
            if isinstance(part.content, str)
            else "\n".join(
                value for value in part.content if isinstance(value, str)
            )
            for message in messages
            for part in message.parts
            if isinstance(part, UserPromptPart)
        )
        if role == "procedure":
            assert _PRIVATE not in prompt and _PROPOSAL not in prompt
        yield await self.answer(role, prompt)

    async def answer(self, role: str, prompt: str) -> str:
        advice = None
        if role == "suivi-instance":
            if _PROPOSAL in prompt:
                assert "2026-01-24" in prompt and "2026-01-28" in prompt
            else:
                assert "2026-02-10" in prompt
            advice = Advice(
                merits="Discutés",
                evidence=_PRIVATE,
                objectives="Issue rapide",
                judgment="Incertain",
                concessions="À vérifier",
                prospects="Ouvertes",
                outcome="Calendrier",
                constraints="Coût",
                recommendation="clarify",
                reason="Frais inconnus",
            )
        answer = {
            "suivi-instance": Finding(
                status="potential",
                rule="À vérifier",
                conditions="Date de notification",
                facts="Acte reçu",
                uncertainty="Coût",
                benefit="Réponse",
                risk="Retard",
                action="Consulter le client",
                mediation=advice,
            ),
            "coordination": Decision(
                strategy="Relecture",
                alerts=(
                    Alert(role="procedure", message="Examiner les délais"),
                ),
            ),
            "procedure": Acknowledgment(impact="Préparer la réponse"),
        }[role]
        return answer.model_dump_json()


class _Session:
    """Use installed skills and native Scribe checkpoints inside this test only."""

    def __init__(self, http: httpx.AsyncClient) -> None:
        self.http = http
        self.registry = PluginRegistry.discover()
        (factory,) = (
            load
            for capability, load in self.registry.toolsets()
            if capability.id == "contentieux_administratif.algorithm.dossier"
        )
        driver = factory()
        assert isinstance(driver, Cabinet)
        self.cabinet = driver
        self.teams = TeamRegistry(
            (),
            tuple(
                WorkflowSkill(
                    capability=skill.capability,
                    instructions=skill.instructions,
                    primary=skill.primary,
                )
                for skill in self.registry.skills()
            ),
        )
        self.state: dict[str, JsonValue] = {}
        self.request = RunRequest(
            prompt="Examiner le nouvel acte reçu dans le dossier.",
            execution_mode="research",
            capability=SecretStr(uuid4().hex + uuid4().hex),
            tool_ids=(
                "contentieux_administratif.algorithm.dossier",
                "contentieux_administratif.mcp.research",
            ),
            execution_context="contentieux_administratif.administratif",
        )

    async def storage(self, key: str, value: JsonValue | None) -> JsonValue:
        if value is None:
            return self.state.get(key)
        self.state[key] = value
        return True

    async def emit(self, activity: str) -> None:
        assert _PRIVATE not in activity and _PROPOSAL not in activity

    def resume(
        self, review: _Review, release: SourceRelease | None = None
    ) -> TaskGraph:
        """Reopen from serialized tasks without sharing in-memory task results."""
        grant = self.request.capability.get_secret_value()
        executor = WorkflowExecutor(
            release=release,
            parent=Dependencies(
                self.http, "", grant, None, StorageMedia(self.http)
            ),
            request=self.request,
            workflow=self.cabinet,
            teams=self.teams,
            catalog=self.registry.catalog,
            policy=SecretPolicy((grant,)),
            team_id="user.team.cabinet",
            agent=NativeAgentBinding(
                Agent[Dependencies, str](deps_type=Dependencies)
            ),
            model=FunctionModel(stream_function=review.model),
            model_settings={},
            base_tools=FunctionToolset(),
            emit=self.emit,
            storage=self.storage,
        )
        return TaskGraph(
            executor,
            self.storage,
            RunUsage(),
            UsageLimits(
                request_limit=64, total_tokens_limit=500000, tool_calls_limit=16
            ),
        )


_EXCERPT = "Le refus témoin a été reçu le 3 janvier 2026."
_REQUESTS = ("Annuler le refus.", "Enjoindre un réexamen.")
_FIXTURE_SIGNER = "Les Traverses de Valdorne"
_FIXTURE_ADDRESS = "8, passage des Tisserands, Valdorne"


class _PageRecord(BaseModel):
    """Observe only the citation fields delivered to the writer."""

    model_config = ConfigDict(
        extra="forbid", strict=True, hide_input_in_errors=True
    )
    page: Page
    event: InstanceId


class _Petition(_Review):
    """Fixed answers delivered through native task prompts, never by injecting a draft."""

    closed = True

    async def answer(self, role: str, prompt: str) -> str:
        assert _EXCERPT in prompt and _PROPOSAL not in prompt
        assert _PRIVATE not in prompt
        if role != "redaction":
            if role == "synthese":
                assert "Constat de procedure" in prompt
                assert "Constat de question" in prompt
            return json.dumps(
                dict(
                    checked=["client", "autorite"]
                    if role == "procedure"
                    else ["refus"],
                    questions={"power": "Pouvoir ?", "ground": "Légalité ?"}
                    if role == "procedure"
                    else {},
                    findings="Constat de " + role,
                    references=[],
                    gaps=["Pouvoir à vérifier"] if role == "procedure" else [],
                )
            )
        assert "Constat de synthese" in prompt
        proof = _PageRecord.model_validate_json(
            prompt.split("PROOF_RECORD ", 1)[1].splitlines()[0]
        )
        return json.dumps(
            dict(
                kind="requete",
                subject="Annulation du refus individuel",
                review=dict(
                    narrative=[
                        dict(
                            text="Le refus a été reçu le 3 janvier 2026 [p1].",
                            pages=[proof.page.model_dump()],
                            events=[proof.event],
                            featured=1,
                        )
                    ],
                    assessments=[
                        dict(
                            key="power",
                            strength="insufficient",
                            change="initial",
                            use="internal",
                            reason="Justificatif absent",
                        ),
                        dict(
                            key="ground",
                            strength="established",
                            change="initial",
                            use="support",
                            reason="Essai de projection",
                            ground=dict(
                                heading="Sur la décision contestée",
                                paragraphs=[
                                    dict(
                                        text="La décision figure au dossier [p1].",
                                        pages=[proof.page.model_dump()],
                                    )
                                ],
                            ),
                        ),
                    ],
                ),
                advice=dict(
                    subject="Contrôle",
                    paragraphs=[
                        dict(
                            points=["power"],
                            text=_PRIVATE,
                            topic=topic,
                            action="client" if topic == "actions" else None,
                        )
                        for topic in (
                            "admissibility",
                            "merits",
                            "risks",
                            "proof",
                            "strategy",
                            "actions",
                        )
                    ],
                    recommendation="Faire vérifier le pouvoir.",
                ),
            )
        )


async def _review_respondent(
    app: ApplicationSession, opened: OpenCase
) -> tuple[Instance, AddressResult]:
    """Qualify the service on the actual opposing party, never a detached copy."""
    (opponent,) = (
        row
        for row in opened.records
        if row.definition.symbol == "Party"
        and row.body.fields.get("name") == opened.owner.respondent
    )
    assert not opponent.body.fields.get("public_postal_address")
    live = os.environ.get("GALADRIL_PUBLIC_DIRECTORY_TEST") == "1"
    service = (
        UUID("e9574875-e653-40e2-bba1-1f4fd55ddcd0") if live else UUID(int=1)
    )

    def synthetic(request: httpx.Request) -> httpx.Response:
        assert not live
        return httpx.Response(
            200,
            json=dict(
                total_count=1,
                results=[
                    dict(
                        id=str(service),
                        nom="Mairie - Commune fictive",
                        code_insee_commune="00000",
                        url_service_public=f"https://lannuaire.service-public.gouv.fr/test/test/{service}",
                        adresse=json.dumps(
                            [
                                dict(
                                    type_adresse="Adresse",
                                    numero_voie="2 rue du Test",
                                    code_postal="75001",
                                    nom_commune="Paris",
                                )
                            ]
                        ),
                    )
                ],
            ),
        )

    sent: list[str] = []

    async def verify(request: httpx.Request) -> None:
        assert request.url.host == "api-lannuaire.service-public.gouv.fr"
        assert request.url.params["where"] == f'id="{service}"'
        assert set(request.url.params) == {"where", "limit", "select"}
        assert not {"authorization", "cookie"} & set(request.headers.keys())
        sent.append(request.method)

    async with httpx.AsyncClient(
        transport=None if live else httpx.MockTransport(synthetic),
        trust_env=False,
        event_hooks={"request": [verify]},
    ) as public:
        roles = {opponent.instance_id: service}
        blocked = await DirectorySpecialist(public, roles)(opponent)
        assert blocked.status == "closed" and not sent
        lead = await DirectorySpecialist(public, roles, True)(opponent)
        assert sent == ["GET"]
    assert lead.status == "candidate" and lead.kind == "administrative"
    assert lead.address and lead.name and lead.digest
    assert ("Lyon" if live else "Commune fictive") in lead.name
    assert ("69001 Lyon" if live else "2 rue du Test") in lead.address
    accepted = sha256(lead.model_dump_json().encode()).hexdigest()
    with pytest.raises(ValueError, match="stale"):
        await persist_reviewed(
            app.store,
            opened.claimant.instance_id,
            lead,
            approved_digest=accepted,
        )
    saved = await Cabinet.persist_party_address(
        app.store, opponent.instance_id, lead, approved_digest=accepted
    )
    assert saved == await app.store.get(opponent.instance_id)
    assert saved.body.fields["public_postal_address"] == lead.address
    assert saved.body.fields["name"] == opened.owner.respondent
    print(
        "E2E stage: "
        + ("live DILA" if live else "synthetic DILA")
        + " respondent reviewed and reloaded through Gateway",
        flush=True,
    )
    return saved, lead


async def _application(
    app: ApplicationSession, http: httpx.AsyncClient, opened: OpenCase
) -> None:
    """Check a separate authorized opening with a controlled one-page original."""
    writer = Writer(app, [])
    sample = await writer.entity(
        "Party",
        name="Association témoin",
        party_kind="legal_person",
        official_identifier="W111111111",
    )

    def directory(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "www.journal-officiel.gouv.fr"
        assert "W111111111" in request.url.params["where"]
        return httpx.Response(
            200,
            json={
                "total_count": 1,
                "results": [
                    dict(
                        id="111111111",
                        numero_rna="W111111111",
                        titre="Association témoin",
                        adresse_actuelle="3 rue Témoin",
                        codepostal_actuel="75001",
                        commune_actuelle="Paris",
                    )
                ],
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(directory)
    ) as fixtures:
        blocked = await identify(fixtures, sample, allow_live=False)
        assert blocked.status == "closed"
        candidate = await identify(fixtures, sample, allow_live=True)
    approved = sha256(candidate.model_dump_json().encode()).hexdigest()
    updated = await persist_reviewed(
        app.store, sample.instance_id, candidate, approved_digest=approved
    )
    assert (
        updated.body.fields["public_postal_address"]
        == "3 rue Témoin, 75001 Paris"
    )
    assert updated.body.fields["name"] == sample.body.fields["name"]
    with pytest.raises(ValueError, match="stale"):
        await persist_reviewed(
            app.store, sample.instance_id, candidate, approved_digest=approved
        )
    print(
        "E2E stage: synthetic directory receipt persisted and reloaded through Gateway",
        flush=True,
    )
    file = await upload_pengolo_file(
        app.scenario.gateway,
        content=_EXCERPT.encode(),
        name="decision.txt",
        mime="text/plain",
        project=UUID(app.workspace).hex,
    )
    assert file.get("projectId") == UUID(app.workspace).hex
    document = string(file, "id")
    digest = sha256(_EXCERPT.encode()).hexdigest()
    act = await writer.entity(
        "ContestedAct", title="du refus individuel", date="2026-01-02"
    )
    await writer.link(
        "ProceedingContestedActs", source=opened.proceeding, target=act
    )
    exhibit = await writer.entity(
        "Exhibit",
        title="Avis de refus",
        number="1",
        fingerprint=digest,
        documents=(document,),
    )
    event = await writer.attributed(
        "TimelineEntry",
        (Assertion(field="description", document=document),),
        occurred_on="2026-01-03",
        description=_EXCERPT,
        kind="notification",
        channel="courriel",
        receipt_on="2026-01-03",
    )
    page = Page(exhibit=exhibit.instance_id, page=1)
    released = (
        _EXCERPT
        + "\nPROOF_RECORD "
        + json.dumps(dict(page=page.model_dump(), event=event.instance_id))
    )
    text_hash = sha256(released.encode()).hexdigest()
    opponent, address = await _review_respondent(app, opened)
    assert address.address and address.digest
    held = (
        opponent,
        opened.case,
        opened.proceeding,
        opened.claimant,
        act,
        exhibit,
        event,
    )
    pin = sha256(
        json.dumps(
            [text_hash, *(row.model_dump_json() for row in held)]
        ).encode()
    ).hexdigest()

    async def read(key: str) -> Instance:
        return await app.store.get(key)

    async def refresh() -> None:
        if (
            await ordered_map(tuple(row.instance_id for row in held), read)
            != held
        ):
            raise PermissionError

    register = PartyRegister(
        scope=pin,
        mandate_receipt=text_hash,
        diagnostic_reason="Synthetic powers and missing applicant address",
        members=(
            AppearanceCheck(
                party="client",
                side="claimant",
                nature="private",
                representation_checked=False,
                source="closed",
                receipt=pin,
                address_kind="unknown",
                name_hash=fingerprint(opened.owner.claimant),
            ),
            AppearanceCheck(
                party="autorite",
                side="respondent",
                nature="public",
                representation_checked=True,
                source="directory",
                receipt=address.digest,
                address_kind="administrative",
                available_at=address.checked_at,
                confirmed=True,
                name_hash=fingerprint(opened.owner.respondent),
                address_hash=fingerprint(address.address),
            ),
        ),
    )
    packet = Packet(
        party_register=register,
        scope=pin,
        cutoff=datetime.now(UTC),
        mandate=" ".join(_REQUESTS),
        parties=("client", "autorite"),
        acts=("refus",),
        route="rep",
        evidence=(0,),
        unresolved=frozenset({"power"}),
    )

    async def authorize() -> Packet:
        await refresh()
        return packet

    session = _Session(http)
    release = SourceRelease(
        pin, (text_hash,), lambda value: value == pin, refresh
    )
    session.request.attachments.append(Attachment(kind="text", text=released))
    reviewer = _Petition()
    graph = session.resume(reviewer, release)
    snapshots: dict[str, str] = {}

    async def record(snapshot: ResearchArchive) -> None:
        await refresh()
        assert snapshot.scope == pin
        assert snapshot.issue_keys == (
            None,
            None,
            "power",
            "ground",
            None,
            None,
        )
        assert len({key for _, key, _ in snapshot.trace}) == 6
        assert len({ref for _, _, ref in snapshot.trace}) == 6
        assert all(role != "redaction" for role, _, _ in snapshot.trace)
        encoded = snapshot.model_dump_json()
        if pin not in snapshots:
            snapshots[pin] = encoded
            raise InterruptedError("after research")
        assert snapshots[pin] == encoded

    async def read_archive() -> ResearchArchive:
        await refresh()
        return ResearchArchive.model_validate_json(snapshots[pin])

    with pytest.raises(InterruptedError, match="after research"):
        await session.cabinet.prepare_application(
            graph, authorize, record_research=record
        )
    assert graph.spent.requests == 6 and "redaction" not in reviewer.roles
    saved = await read_archive()
    continuation = session.resume(reviewer, release)
    result = await session.cabinet.prepare_application(
        continuation, authorize, record_research=record
    )
    assert saved.reports == result.reports and saved.trace == result.trace[:-1]
    assert continuation.spent.requests == 1
    print(
        "E2E stage: two distinct issue reports saved before writing and only the draft executed on resume",
        flush=True,
    )
    assert reviewer.roles == [
        "procedure",
        "faits",
        "question",
        "question",
        "objections",
        "synthese",
        "redaction",
    ]
    assert result.unresolved == (
        "lookup.client",
        "address.client",
        "representation.client",
        "procedure",
        "discovery.power",
        "jurisprudence.power",
        "normes.power",
        "discovery.ground",
        "jurisprudence.ground",
        "normes.ground",
    )
    assert (
        len(result.trace) == 7
        and graph.spent.requests + continuation.spent.requests == 7
    )
    assert not any(key.startswith("public_report:") for key in session.state)
    replay = session.resume(reviewer, release)
    again = await session.cabinet.prepare_application(replay, authorize)
    assert (
        again == result
        and replay.spent.requests == 0
        and len(reviewer.roles) == 7
    )
    print(
        "E2E stage: seven closed research tasks restored without another provider call",
        flush=True,
    )
    dossier = Dossier(
        case=opened.case,
        proceeding=opened.proceeding,
        author=opened.claimant,
        requests=_REQUESTS,
        events=(event,),
        exhibits=(exhibit,),
        unresolved=packet.unresolved,
        challenged_acts=packet.acts,
        research_questions=frozenset(dict(result.questions)),
        approved_support=frozenset({"ground"}),
    )
    with pytest.raises(ValueError, match="Missing or repeated challenged act"):
        await record_draft(
            writer,
            result.submission,
            replace(dossier, challenged_acts=()),
            served={},
        )
    with pytest.raises(ValueError, match="Unresolved research disposition"):
        await record_draft(
            writer,
            result.submission,
            replace(
                dossier,
                research_questions=dossier.research_questions | {"lost"},
            ),
            served={},
        )
    with pytest.raises(ValueError, match="Unconsulted"):
        await record_draft(writer, result.submission, dossier, served={})
    confirmed = replace(dossier, consulted_pages=frozenset({page}))
    filing = await record_draft(writer, result.submission, confirmed, served={})
    selection = Selection(
        case_id=opened.case.instance_id,
        proceeding_id=opened.proceeding.instance_id,
        author_id=opened.claimant.instance_id,
        filing_id=filing.instance_id,
        signed_on=packet.cutoff.date(),
        exhibit_checks=(
            ExhibitCheck(exhibit=page.exhibit, fingerprint=digest, pages=1),
        ),
        consulted_pages=confirmed.consulted_pages,
    )
    projection = await prepare_pleading(app.store, selection)
    assert projection.variables["relief"] == "\n\n".join(_REQUESTS)
    assert _PRIVATE not in json.dumps(projection.variables)
    assert _PRIVATE not in filing.model_dump_json()
    assert projection.review_issues
    assert address.address in projection.variables["opponents"]
    assert not any(
        key == opponent.instance_id for key, _ in projection.address_searches
    )
    assert any(
        key == opened.claimant.instance_id
        for key, _ in projection.address_searches
    )
    output = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"]) / "application"
    output.mkdir()
    await asyncio.to_thread(
        compile_pleading, dict(projection.variables), output
    )
    pdf = await asyncio.to_thread((output / "requete.pdf").read_bytes)
    text = await asyncio.to_thread(court_copy_text, pdf)
    assert _PRIVATE not in text
    assert opened.owner.respondent in text and address.address in text
    assert text.count(address.address) == 1
    # The dedicated compiler binds the applicant from its synthetic vault.
    # Neither the vault address nor the review belongs in the model's output.
    assert _FIXTURE_ADDRESS not in json.dumps(
        projection.variables, ensure_ascii=False
    )
    applicant_block, separator, remainder = text.partition("POUR")[2].partition(
        "CONTRE"
    )
    respondent_block, subject, _ = remainder.partition("OBJET")
    assert separator and subject
    assert (
        _FIXTURE_SIGNER in applicant_block
        and _FIXTURE_ADDRESS in applicant_block
    )
    assert (
        opened.owner.respondent in respondent_block
        and address.address in respondent_block
    )
    assert (
        _FIXTURE_ADDRESS not in respondent_block
        and address.address not in applicant_block
    )
    assert text.count(_FIXTURE_ADDRESS) == 1
    print(
        "E2E stage: vault and public addresses printed once each under their respective parties",
        flush=True,
    )
    print(
        "E2E stage: approved respondent address preserved through GOL and compiled application",
        flush=True,
    )
    print(
        "E2E stage: both requests and checked evidence preserved in diagnostic projection",
        flush=True,
    )
    grant = replace(app.grant(exhibit, "readers"), relation="writers")
    token = await app.scenario.spicedb.delete_fenced(grant)
    try:
        assert not await app.scenario.spicedb.allowed_since(
            resource_type="gol_resource",
            resource_id=grant.resource_id,
            permission="read",
            user_id=UPLOADER_ID,
            minimum_revision=token,
        )
        with pytest.raises(InstanceRejected):
            await read_archive()
        print(
            "E2E stage: revoked evidence blocks the private research snapshot",
            flush=True,
        )
        for engine in (graph, continuation, session.resume(reviewer, release)):
            with pytest.raises(InstanceRejected):
                await engine.run(next(iter(graph.specs.values())))
            assert not engine.results
        with pytest.raises((InstanceRejected, ValueError)):
            await prepare_pleading(app.store, selection)
        assert len(reviewer.roles) == 7
        print(
            "E2E stage: exhibit revocation prevents live and resumed Scribe and GOL reads",
            flush=True,
        )
    finally:
        await app.scenario.spicedb.touch(grant)


async def _exercise(
    app: ApplicationSession, http: httpx.AsyncClient, document: str
) -> None:
    opened = await open_case(
        app,
        Owner(
            claimant=_FIXTURE_SIGNER,
            respondent="Commune de Lyon"
            if os.environ.get("GALADRIL_PUBLIC_DIRECTORY_TEST") == "1"
            else "Commune fictive",
            court="Tribunal administratif de test",
            court_address="1 rue du Test",
            seat=None,
            claimant_representative="sa présidente",
            respondent_representative="son maire",
        ),
        "Demande de réexamen",
        claimant_kind="legal_person",
        respondent_kind="legal_person",
    )
    await _application(app, http, opened)
    scope = CabinetScope(
        case=opened.case.instance_id,
        proceeding=opened.proceeding.instance_id,
        party=opened.claimant.instance_id,
        side="claimant",
    )
    posted = datetime(2026, 1, 9, 10, tzinfo=UTC)
    now = posted.replace(day=16)
    assert posted.astimezone(ZoneInfo("Europe/Paris")).hour == 11
    item = Incoming(
        "offer",
        Notice(
            kind=Kind.NOTIFICATION,
            at=posted,
            available=now,
            court_zone="Europe/Paris",
            mediation="proposal",
            duty="recipient",
            obligation="reply",
            tele_recours=TeleRecours(
                posted=posted,
                unread_through=now,
                statutory_month=False,
                closed_days=(),
            ),
            regime=Regime(
                rule="Délai fixé par acte fictif",
                version="1",
                unit="days",
                count=15,
            ),
        ),
        _PROPOSAL,
        documents=(document,),
    )
    writer = Writer(app, [])
    session = _Session(http)
    cabinet = session.cabinet

    async def interrupt(after: str, expected: list[str]) -> None:
        """Withdraw the triggering GOL grant while one specialist is active."""

        class Interrupt(_Review):
            async def answer(self, role: str, prompt: str) -> str:
                result = await super().answer(role, prompt)
                if role == after:
                    (trigger,) = (
                        row
                        for row in writer.saved
                        if row.definition.symbol == "TimelineEntry"
                    )
                    grant = replace(
                        app.grant(trigger, "readers"), relation="writers"
                    )
                    revision = await app.scenario.spicedb.delete_fenced(grant)
                    assert not await app.scenario.spicedb.allowed_since(
                        resource_type="gol_resource",
                        resource_id=grant.resource_id,
                        permission="read",
                        user_id=UPLOADER_ID,
                        minimum_revision=revision,
                    )
                return result

        interrupted = Interrupt()
        with pytest.raises(InstanceRejected):
            await cabinet.accept(
                session.resume(interrupted), app.store, writer, scope, item, now
            )
        assert interrupted.roles == expected
        assert not any(
            row.definition.symbol == "Position" for row in writer.saved
        )
        (trigger,) = (
            row
            for row in writer.saved
            if row.definition.symbol == "TimelineEntry"
        )
        with pytest.raises(InstanceRejected):
            await app.store.get(trigger.instance_id)
        await app.scenario.spicedb.touch(
            replace(app.grant(trigger, "readers"), relation="writers")
        )
        assert await app.store.get(trigger.instance_id) == trigger
        print(
            f"E2E stage: interrupted after {after} without downstream delivery",
            flush=True,
        )

    await interrupt("suivi-instance", ["suivi-instance"])
    await interrupt("coordination", ["coordination"])
    reviewer = _Review()
    graph = session.resume(reviewer)
    first = await cabinet.accept(graph, app.store, writer, scope, item, now)
    for symbol in (
        "TimelineEntry",
        "CaseTimeline",
        "CaseDeadlines",
        "Position",
    ):
        assert sum(row.definition.symbol == symbol for row in writer.saved) == 1
    writes = len(writer.saved)
    fresh = app.app.client(
        http,
        app.scenario.uploader_token,
        app.installation,
        app.workspace,
        workspace_kind="project",
    )
    assert await cabinet.accept(graph, fresh, writer, scope, item, now) == first
    assert len(writer.saved) == writes
    assert reviewer.roles == ["procedure"]
    assert len(graph.results) == 3
    assert graph.spent.requests == 1
    assert graph.recovered.requests == 2
    assert graph.usage.requests == 3
    print(
        "E2E stage: resumed two Scribe checkpoints and invoked only the pending specialist",
        flush=True,
    )
    keys = (first.instance_id,)
    history = await cabinet.restore_history(fresh, scope, keys, now)
    (event,) = history
    source = await fresh.get(event.event)
    assert source.body.documents == (document,)
    (deadline,) = schedule(history, now)
    assert deadline.day == date(2026, 1, 24)
    assert deadline.legal_day == date(2026, 1, 28)
    assert deadline.legal_start == date(2026, 1, 13)
    saved = Revision.model_validate_json(
        string((await fresh.get(first.instance_id)).body.fields, "argument")
    )
    assert (
        saved.finding.mediation and saved.finding.mediation.evidence == _PRIVATE
    )
    (link,) = await fresh.search(
        InstanceSearch(symbol="CaseDeadlines", related_to=event.event, limit=2)
    )
    assert link.body.roles["proceeding"] == (scope.proceeding,)
    (audit_id,) = link.body.roles["target"]
    audit = await fresh.get(audit_id)
    assert audit.body.fields["candidate_date"] == "2026-01-28"
    assert _PRIVATE not in audit.model_dump_json()
    print(
        "E2E stage: private advice and two distinct deadline dates restored",
        flush=True,
    )
    prefs = Preferences()
    initial = await cabinet.reminders(fresh, scope, keys, now, prefs)
    assert initial and initial == await cabinet.reminders(
        fresh, scope, keys, now, prefs
    )
    delivered = Delivery(key=initial[0].key, state="delivered", at=now)
    assert initial[1:] == await cabinet.reminders(
        fresh, scope, keys, now, prefs, (delivered,)
    )
    approval = Authorization(
        assessment=first.instance_id, revision=first.revision, choice="extend"
    )
    draft = await cabinet.draft_mediation(fresh, writer, scope, approval, now)
    selection = Selection(
        case_id=scope.case,
        proceeding_id=scope.proceeding,
        author_id=scope.party,
        filing_id=draft.instance_id,
        signed_on=now.date(),
        mediation=approval,
    )
    letter = await prepare_pleading(fresh, selection)
    assert not letter.review_issues
    assert _PRIVATE not in str(letter.variables)
    assert not letter.variables["exhibits"]
    assert initial == await cabinet.reminders(fresh, scope, keys, now, prefs)
    print(
        "E2E stage: authorized extension draft leaves original reminders active",
        flush=True,
    )
    output = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"]) / "mediation"
    output.mkdir()
    await asyncio.to_thread(
        compile_pleading, dict(letter.variables), output, companion_letter=True
    )
    pdf = await asyncio.to_thread((output / "requete.pdf").read_bytes)
    text = await asyncio.to_thread(court_copy_text, pdf)
    assert _PRIVATE not in text and "prolongation" in text.lower()
    print(
        "E2E stage: public letter compiled without private advice", flush=True
    )
    later = now.replace(day=19)
    update = Incoming(
        "extension",
        Notice(
            kind=Kind.NOTIFICATION,
            at=later,
            available=later,
            mediation="proposal",
            duty="recipient",
            obligation="reply",
            court_zone="Europe/Paris",
            replaces=event.event,
        ),
        "Délai prolongé au 10 février 2026 à 12 h 30.",
        history=history,
    )
    second = await cabinet.accept(graph, fresh, writer, scope, update, later)
    with pytest.raises(ValueError):
        await cabinet.reminders(fresh, scope, keys, later, prefs)
    revised = (*keys, second.instance_id)
    updated = await cabinet.restore_history(fresh, scope, revised, later)
    (current,) = schedule(updated, later)
    assert current.legal_day == date(2026, 2, 10)
    assert current.remaining_seconds == 22 * 86400 + 5400
    assert await fresh.get(audit_id) == audit
    revised_plan = await cabinet.reminders(fresh, scope, revised, later, prefs)
    assert revised_plan and {a.key for a in initial}.isdisjoint(
        a.key for a in revised_plan
    )
    print(
        "E2E stage: extension replaces alerts and preserves original review",
        flush=True,
    )
    with pytest.raises(ValueError):
        await prepare_pleading(fresh, selection)
    renewed = Authorization(
        assessment=second.instance_id,
        revision=second.revision,
        choice="clarify",
    )
    reply = await cabinet.draft_mediation(fresh, writer, scope, renewed, later)
    assert "9 janvier 2026" in string(reply.body.fields, "body")
    amended = Selection(
        case_id=scope.case,
        proceeding_id=scope.proceeding,
        author_id=scope.party,
        filing_id=reply.instance_id,
        signed_on=later.date(),
        mediation=renewed,
    )
    assert not (await prepare_pleading(fresh, amended)).review_issues
    print(
        "E2E stage: fresh approval preserves original invitation date",
        flush=True,
    )
    grant = replace(app.grant(source, "readers"), relation="writers")
    token = await app.scenario.spicedb.delete_fenced(grant)
    try:
        assert not await app.scenario.spicedb.allowed_since(
            resource_type="gol_resource",
            resource_id=grant.resource_id,
            permission="read",
            user_id=UPLOADER_ID,
            minimum_revision=token,
        )
        with pytest.raises(InstanceRejected):
            await fresh.get(event.event)
        with pytest.raises((InstanceRejected, ValueError)):
            await cabinet.reminders(fresh, scope, revised, later, prefs)
        with pytest.raises((InstanceRejected, ValueError)):
            await prepare_pleading(fresh, amended)
        assert reviewer.roles == [
            "procedure",
            "suivi-instance",
            "coordination",
            "procedure",
        ]
        print(
            "E2E stage: revoked receipt blocks reminders and reprojection",
            flush=True,
        )
    finally:
        await app.scenario.spicedb.touch(grant)


async def _run() -> None:
    async with (
        gateway_scenario(
            models=True,
            synthetic_legal=True,
            scribe_plugins=("utils", "law", "contentieux_administratif"),
            approved_catalog=official_catalog(),
        ) as session,
        httpx.AsyncClient(
            verify=gateway_tls_context(), timeout=60, trust_env=False
        ) as http,
    ):
        workspace = str(uuid4())
        base = await install(
            "law", "law.algorithm.open_case", session, http, workspace
        )
        admin = await install(
            "contentieux_administratif",
            "contentieux_administratif.algorithm.propose_evidence",
            session,
            http,
            workspace,
            foundation=base,
        )
        project = await execute_pengolo_object_mutation(
            session.gateway,
            "savePengoloProject",
            {
                "name": "Procédure témoin",
                "icon": "folder",
                "color": "#d97706",
                "shared": False,
                "roles": [],
                "contextMode": "project",
            },
        )
        key = string(project, "id")
        file = await upload_pengolo_file(
            session.gateway,
            content=_PROPOSAL.encode(),
            name="proposal.txt",
            mime="text/plain",
            project=key,
        )
        assert file.get("projectId") == key
        scope = str(UUID(key))
        app = replace(
            admin,
            project=True,
            workspace=scope,
            store=admin.app.client(
                http,
                session.uploader_token,
                admin.installation,
                scope,
                workspace_kind="project",
            ),
        )
        print("E2E stage: private project and original ready", flush=True)
        await _exercise(app, http, string(file, "id"))


def test_procedural_receipts() -> None:
    """Check receipt-driven readiness against live authorization, persistence and compilation."""
    asyncio.run(_run())


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", "--tb=short"]
        )
    )
