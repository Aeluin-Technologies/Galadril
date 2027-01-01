"""Exercise GOL to native PDF with disposable data and no model or scoring inputs."""

import asyncio
import hashlib
import json
import os
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from time import perf_counter
from uuid import UUID, uuid4

import httpx
import pytest
from assertions import eventually, require_json_object, require_mapping
from authentication import authenticated_token, login_user
from business_library import Library, require_rejection, working_rows
from business_persistence import OpenCase, Saved, Writer, open_case, persist
from business_references import MandateItem, review_decisions
from business_submission import Owner, close_trial, model_output
from clients import (
    UPLOADER_ID,
    GatewayClient,
    GraphQLOperationError,
    gateway_tls_context,
)
from evidence_budget import EvidenceBudget
from galadril_plugin_sdk.scribe import Question, TaskResult, TaskSpec
from galadril_plugins.contentieux_administratif.litigation.calendar import (
    Act,
    JudgmentSections,
    Kind,
    Notice,
)
from galadril_plugins.contentieux_administratif.litigation.incidents import (
    Acknowledgment,
    Alert,
    Decision,
    Finding,
    InstructionPlan,
    JudgmentReview,
    RemedyReply,
    Revision,
)
from galadril_plugins.contentieux_administratif.litigation.inquiry import (
    Inquiry,
)
from galadril_plugins.contentieux_administratif.litigation.monitor import (
    CabinetScope,
    Incoming,
    admit,
    timeline_fields,
)
from galadril_plugins.contentieux_administratif.litigation.research_graph import (
    WorkingRecord,
    record_inquiry,
)
from galadril_plugins.contentieux_administratif.litigation.tools import tools
from galadril_plugins.contentieux_administratif.pleadings import (
    Dossier,
    Selection,
    Submission,
    prepare_pleading,
    record_draft,
)
from galadril_plugins.law.strategy import Assessment, SelectionReview
from galadril_plugins.law.writing import Ground, Passage
from gateway_scenario import GatewayScenario, gateway_scenario
from gateway_scenario import require_nonempty_string_field as string
from official_applications import ApplicationSession, install, official_catalog
from pengolo import GenerationFailure, completed_pengolo_generation
from pengolo_library import execute_pengolo_object_mutation, upload_pengolo_file

from tests.e2e.law_document.pdf_test import compile_pleading, court_copy_text

_DECISION = b"Decision de test du 4 mars 2026"


async def _sources(session: GatewayScenario) -> Library:
    """Create distinct authorized originals for the two citation namespaces."""
    project = await execute_pengolo_object_mutation(
        session.gateway,
        "savePengoloProject",
        {
            "name": "Projet témoin",
            "icon": "folder",
            "color": "#d97706",
            "shared": False,
            "roles": [],
            "contextMode": "project",
        },
    )
    scope = string(project, "id")

    async def put(name: str, content: bytes) -> str:
        record = await upload_pengolo_file(
            session.gateway,
            content=content,
            name=name,
            mime="text/plain",
            project=scope,
        )
        assert record.get("projectId") == scope
        return string(record, "id")

    decision = _DECISION
    digest = hashlib.sha256(decision).hexdigest()
    exhibit = await put("acte.txt", decision)
    message = await put("temoin.txt", b"Reception du refus le 5 mars 2026")
    budget = EvidenceBudget()
    (key,) = budget.admit((hashlib.sha256(b"<fixture@case.test>").hexdigest(),))
    return Library(
        scope,
        {digest: exhibit},
        {message: key},
        budget,
        {},
        (exhibit,),
        (digest,),
        0,
        page_receipts={"control": (digest, 1)},
    )


async def _instruct(
    app: ApplicationSession, library: Library, opened: OpenCase
) -> WorkingRecord:
    """Bind the independent control to a synthetic dated source and opposing records."""
    inquiry = Inquiry.model_validate(
        {
            "issues": [
                {
                    "topic": topic,
                    "rule": "Règle de contrôle fictive",
                    "conditions": "Date et contenu de la notification",
                    "on": date(2026, 3, 5),
                    "support": ["M01"],
                    "against": ["D01"],
                    "objection": "Motivation du refus",
                    "gap": "Pièce complémentaire à rechercher"
                    if topic == "power"
                    else "",
                    "authorities": ["LEGIARTI000000000123"],
                }
                for topic in (
                    "venue",
                    "admissibility",
                    "power",
                    "procedure",
                    "merits",
                    "relief",
                )
            ],
            "versions": [
                {
                    "identifier": "LEGIARTI000000000123",
                    "label": "Article 1 du règlement fictif",
                    "start": date(2026, 1, 1),
                    "end": None,
                }
            ],
        }
    )
    assert inquiry.review_consultations([]).follow_up == {
        f"q{index}": ("not_in_catalog",) for index in range(1, 7)
    }
    resolution = inquiry.review_consultations(inquiry.versions)
    assert not resolution.follow_up
    assert resolution.inquiry == inquiry
    inquiry = resolution.inquiry
    started = perf_counter()
    prepared = await record_inquiry(
        Writer(app, []),
        case=opened.case,
        proceeding=opened.proceeding,
        claimant=opened.claimant,
        aliases=library.aliases(),
        inquiry=inquiry,
        observed={"D01", "M01"},
        consulted={inquiry.versions[0].fingerprint(): "b" * 64},
        day=date(2026, 3, 6),
    )
    print(
        f"E2E stage: inquiry rows={len(prepared.records)} ms={round((perf_counter() - started) * 1000)}",
        flush=True,
    )
    assert len(prepared.notes) == 1
    assert [q.topic for q in prepared.questions] == [
        i.topic for i in inquiry.issues
    ]
    for q in prepared.questions:
        assert [
            r.body.fields["grounds"]
            for r in q.participants
            if r.definition.symbol == "Position"
        ] == [q.topic]
    await prepared.recheck(app.store)
    await _verify_reuse(app, prepared)
    return prepared


async def _verify_reuse(app: ApplicationSession, graph: WorkingRecord) -> None:
    """Concurrent recalls may share an active read, never the next request."""
    from galadril_plugin_sdk.instances import Instance

    class Meter:
        def __init__(self) -> None:
            self.reads: dict[str, int] = {}
            self.revoked = False

        async def get(self, identifier: str, /) -> Instance:
            self.reads[identifier] = self.reads.get(identifier, 0) + 1
            if self.revoked:
                raise PermissionError("Changed consent")
            return await app.store.get(identifier)

    meter = Meter()
    reports = await working_rows(graph, meter)
    assert len(reports) == len(graph.questions) == 6
    assert all(b"LEGIARTI000000000123" in report for report in reports)
    assert all(meter.reads[p.instance_id] < len(reports) for p in graph.anchors)
    assert len(graph.notes) == 1
    assert meter.reads[graph.notes["LEGIARTI000000000123"].instance_id] >= 1
    before = sum(meter.reads.values())
    meter.revoked = True
    with pytest.raises(ExceptionGroup) as rejected:
        await working_rows(graph, meter)
    assert rejected.value.subgroup(PermissionError) is not None
    assert sum(meter.reads.values()) > before


async def _recall(app: ApplicationSession, saved: Saved) -> None:
    """Exercise Gateway field consent and revocation without a live provider."""
    session = app.scenario
    root = saved.case
    view = await app.store.context(root.instance_id)
    grants = tuple(app.grant(row, "readers") for row in view.instances)
    consent = {
        "selectedFields": ["title"],
        "expectedRevision": root.revision,
        "expectedDigest": root.definition.sha256,
        "consent": True,
    }
    binding = {
        "capabilityId": app.app.capability,
        "version": app.app.version,
        "revision": app.installation,
        "workspaceId": app.selector,
        "instanceId": root.instance_id,
        "facts": consent,
    }

    async def send() -> dict[str, object]:
        # Sending reauthorizes the entire graph and persists a temporary turn.
        # Match the project API read budget without retrying this mutation.
        gateway = GatewayClient(read_timeout=60.0)
        try:
            return await execute_pengolo_object_mutation(
                gateway,
                "sendPengolo",
                {
                    "prompt": json.dumps(
                        dict(
                            entity_id="unused",
                            causal_entity_id="unused",
                            question="Relire le champ autorisé",
                            fact_receipt=True,
                        )
                    ),
                    "modelAlias": "fixture",
                    "temporary": True,
                    "pluginContext": binding,
                    "idempotencyKey": str(uuid4()),
                },
            )
        finally:
            await gateway.close()

    await session.spicedb.touch(*grants)
    try:
        started = perf_counter()
        await app.store.model_context(root.instance_id)
        print(
            f"E2E stage: authorized model projection nodes={len(view.instances)} ms={round((perf_counter() - started) * 1000)}",
            flush=True,
        )
        sent = await send()
        identifier = string(
            require_mapping(sent.get("generation"), "generation"), "id"
        )

        # Every temporary read rebuilds the authorized neighborhood. Avoid
        # competing with Scribe for the same checks during field delivery.
        delay = 2

        async def response() -> dict[str, object]:
            nonlocal delay
            await asyncio.sleep(delay)
            delay = min(delay * 2, 12)
            return await completed_pengolo_generation(
                session.gateway, identifier, temporary=True
            )

        page = await eventually(
            response,
            timeout_seconds=210,
            description="Temporary field projection",
            abort_on=(GenerationFailure, GraphQLOperationError),
        )
        message = require_mapping(page.get("message"), "assistant")
        payload = string(message, "text")
        expected = json.dumps(
            {
                "revision": root.revision,
                "sha256": root.definition.sha256,
                "fields": {"title": root.body.fields["title"]},
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        assert require_json_object(payload, "field receipt") == {
            "facts": hashlib.sha256(expected.encode()).hexdigest()
        }
        print(
            f"E2E stage: selected field delivered ms={round((perf_counter() - started) * 1000)}",
            flush=True,
        )
    finally:
        for grant in grants:
            await session.spicedb.delete(grant)
    with pytest.raises(GraphQLOperationError) as revoked:
        await send()
    require_rejection(revoked.value, "sendPengolo")
    assert await app.store.get(root.instance_id) == root
    print("E2E stage: model transfer revoked", flush=True)


async def _motion(
    app: ApplicationSession, opened: OpenCase, output: Path
) -> None:
    """Persist and compile two requests independently of the private recommendation."""
    plan = InstructionPlan(
        measures=("production", "formal_notice"),
        reason="Option confidentielle",
        checks="Vérifier la prorogation",
    )
    requests = (
        "Je sollicite la production du registre.",
        "Je sollicite une mise en demeure.",
    )
    dossier = Dossier(
        case=opened.case,
        proceeding=opened.proceeding,
        author=opened.claimant,
        requests=requests,
        approved_support=frozenset({"delai"}),
        instruction=plan,
    )
    ground = Ground(
        heading="Analyse du retard",
        paragraphs=(
            Passage(text="Le délai imparti paraît expiré."),
            Passage(text="Une prorogation reste possible."),
        ),
    )
    review = SelectionReview(
        assessments=(
            Assessment(
                key="delai",
                change="initial",
                use="support",
                reason="Contrôle interne",
                ground=ground,
            ),
        )
    )
    submission = Submission(
        kind="demande_instruction",
        subject="Communication du registre et calendrier",
        review=review,
    )
    row = await record_draft(Writer(app, []), submission, dossier, served={})
    assert (await app.store.get(row.instance_id)).body.fields[
        "requested_measures"
    ] == list(plan.measures)
    selection = Selection(
        case_id=opened.case.instance_id,
        proceeding_id=opened.proceeding.instance_id,
        author_id=opened.claimant.instance_id,
        filing_id=row.instance_id,
        signed_on=date(2026, 5, 8),
    )
    result = await prepare_pleading(app.store, selection)
    assert result.variables["relief"] == "\n\n".join(requests)
    assert all(
        v not in str(result.variables)
        for v in (plan.reason, plan.checks, ground.heading)
    )
    output.mkdir(mode=0o700)
    await asyncio.to_thread(
        compile_pleading, dict(result.variables), output, companion_motion=True
    )
    print("E2E stage: motion reread and compiled", flush=True)


class _ReviewControl:
    """Supply fixed private assessments to exercise the real GOL transport only."""

    def __init__(self) -> None:
        self.lodged = ""
        self.hearing_conflicts: list[bool] = []
        self.roles: list[str] = []
        self.results: dict[str, TaskResult] = {}
        self.waiting: dict[str, float] = {}

    async def run(self, spec: TaskSpec) -> TaskResult:
        self.roles.append(spec.role)
        if spec.role == "suivi-instance":
            self.hearing_conflicts.append(
                "verify_hearing_target" in spec.prompt
            )
        audit = None
        if self.lodged:
            if spec.role == "suivi-instance":
                assert (
                    '"déposé":['
                    + json.dumps(self.lodged, ensure_ascii=False)
                    + "]"
                    in spec.prompt
                )
                assert '"revue_provisoire_obligatoire":false' in spec.prompt
                assert "Contrôle humain" not in spec.prompt
                for field in (
                    '"actes_reçus":[',
                    '"request_number":1',
                    '"satisfies_numbers":[1]',
                    '"submission_number":1',
                    '"hearing_state":"scheduled"',
                    '"hearing_state":"postponed"',
                    '"hearing_state":"held"',
                    '"rapporteur_direction":"Annulation proposée"',
                    '"rapporteur_proposal":"Annulation et réexamen"',
                    '"rapporteur_summary":"Vice de procédure"',
                ):
                    assert field in spec.prompt
            else:
                assert '"actes_reçus":' not in spec.prompt
                if spec.role == "appel":
                    packet = require_json_object(
                        spec.prompt.splitlines()[-1], "remedy material"
                    )
                    assert packet == {
                        "client": "claimant",
                        "alerte": "Examiner le registre",
                        "jugement": "Vu la requête. Motif du jugement témoin. Article 1er. Rejet.",
                        "déposé": [self.lodged],
                        "examen_provisoire": False,
                    }
                else:
                    assert "Refus du 4 mars 2026" not in spec.prompt
            audit = JudgmentReview(
                visas="Requête visée",
                reasons="Motifs à examiner",
                operative_part="Rejet",
                relief="Vérifier toutes les demandes",
                operative_grounds="Vérifier chaque moyen",
                branches_and_arguments="Distinguer arguments et branches",
                procedural_objections="Vérifier les communications",
                merits="À apprécier",
                response_to_appeal="Préserver les droits",
            )
        response = {
            "suivi-instance": Finding(
                status="potential",
                rule="À vérifier",
                conditions="Contrôle humain",
                facts="Acte reçu",
                uncertainty="Contenu à examiner",
                benefit="Réponse possible",
                risk="Omission",
                action="Vérifier la pièce",
                judgment=audit,
            ),
            "coordination": Decision(
                strategy="Relecture",
                alerts=(
                    Alert(
                        role="appel" if audit else "procedure",
                        message="Examiner le registre",
                    ),
                ),
            ),
            "appel": (
                RemedyReply(
                    impact="Vérifier les voies de recours",
                    objection="Contrôler la minute",
                    judgment_excerpt="Article 1er. Rejet.",
                    filing_excerpts=(self.lodged[:100].strip(),),
                )
                if self.lodged
                else None
            ),
            "procedure": Acknowledgment(impact="Contrôler la production"),
        }[spec.role]
        assert response is not None
        result = TaskResult(id=spec.id, content=response.model_dump_json())
        self.results[spec.id] = result
        return result

    async def run_many(
        self, specs: tuple[TaskSpec, ...]
    ) -> tuple[TaskResult, ...]:
        raise AssertionError("Unexpected group")

    async def investigate(
        self,
        questions: tuple[Question, ...],
        workers: dict[str, tuple[str, ...]],
        *,
        coordinator_calls: int = 0,
    ) -> tuple[TaskResult, ...]:
        raise AssertionError("Unexpected delegation")


async def _procedural_acts(
    app: ApplicationSession, opened: OpenCase, project: str, pdf: Path
) -> None:
    """Round-trip the procedural facts and distinguish the opinion from the judgment."""
    scope = CabinetScope(
        case=opened.case.instance_id,
        proceeding=opened.proceeding.instance_id,
        party=opened.claimant.instance_id,
        side="claimant",
    )
    writer = Writer(app, [])
    base = datetime(2026, 5, 10, 10, tzinfo=UTC)
    listed = base + timedelta(days=20)
    held = listed + timedelta(days=7)
    now = held + timedelta(days=9)
    judgment = await writer.entity(
        "JudicialDecision",
        kind="judgment",
        date=now.date().isoformat(),
        disposition="Article 1er. Rejet.",
    )
    await writer.link(
        "ProceedingDecisions", source=opened.proceeding, target=judgment
    )
    content = await asyncio.to_thread(pdf.read_bytes)
    lodged = await asyncio.to_thread(court_copy_text, content)
    assert "Refus du 4 mars 2026" in lodged
    record = await upload_pengolo_file(
        app.scenario.gateway,
        content=content,
        name="requete.pdf",
        mime="application/pdf",
        project=project,
    )
    assert record.get("projectId") == project
    identifier = string(record, "id")
    download = await execute_pengolo_object_mutation(
        app.scenario.gateway, "pengoloDownload", {"id": identifier}
    )
    path = string(download, "url")
    assert path == f"/pengolo/files/{identifier}"
    async with httpx.AsyncClient(
        base_url="https://127.0.0.1:18080",
        verify=gateway_tls_context(),
        timeout=30,
        trust_env=False,
    ) as client:
        loaded = await client.get(
            path,
            headers={
                "authorization": "Bearer " + authenticated_token(UPLOADER_ID)
            },
        )
        assert loaded.status_code == 200 and loaded.content == content
    print("E2E stage: exact passive PDF recovered from library", flush=True)
    copy = await writer.entity(
        "Filing",
        title="Copie témoin",
        kind="requete",
        revision_number="1",
        documents=(identifier,),
    )
    await writer.link(
        "CaseFilings",
        source=opened.case,
        proceeding=opened.proceeding,
        target=copy,
    )
    sections = JudgmentSections(
        visas="Vu la requête.",
        reasons="Motif du jugement témoin.",
        disposition="Article 1er. Rejet.",
    )
    entries = (
        Notice(
            kind=Kind.INQUIRY,
            at=base,
            available=base,
            due=listed,
            measures=("production",),
            items=("Registre",),
        ),
        Notice(
            kind=Kind.FILING,
            at=base,
            available=base,
            court_copy=copy.instance_id,
        ),
        Notice(
            kind=Kind.SUMMONS,
            at=base,
            available=base,
            hearing=listed,
            ordinary_notice=True,
        ),
        Notice(
            kind=Kind.CANCEL_HEARING,
            at=base,
            available=base,
            previous_hearing=listed - timedelta(days=1),
        ),
        Notice(
            kind=Kind.POSTPONE,
            at=base,
            available=base,
            previous_hearing=listed,
            hearing=held,
        ),
        Notice(
            kind=Kind.OPINION_NOTICE,
            at=listed,
            available=listed,
            hearing=held,
            rapporteur_direction="Annulation proposée",
        ),
        Notice(kind=Kind.HEARING, at=held, available=held),
        Notice(
            kind=Kind.OPINION,
            at=held,
            available=held,
            rapporteur_summary="Vice de procédure",
            rapporteur_proposal="Annulation et réexamen",
        ),
        Notice(
            kind=Kind.JUDGMENT,
            at=now,
            available=now,
            decision=judgment.instance_id,
            judgment_sections=sections,
        ),
    )
    graph = _ReviewControl()
    cabinet = tools()
    identifiers: tuple[str, ...] = ()
    submitted: tuple[str, ...] = ()
    history: tuple[Act, ...] = ()
    for entry in entries:
        projection = "Acte vérifié"
        if entry.kind == Kind.FILING:
            projection = lodged
        if entry.kind == Kind.JUDGMENT:
            projection = (
                "Vu la requête. Motif du jugement témoin. Article 1er. Rejet."
            )
            graph.lodged = lodged
        item = Incoming(
            reference=entry.kind.value,
            notice=entry,
            projection=projection,
            history=history,
            submitted=submitted if entry.kind == Kind.JUDGMENT else (),
        )
        receipt = await admit(app.store, writer, scope, item, now)
        saved = await app.store.get(receipt.act.event)
        assert saved.definition.module_version == "0.9.0"
        assert all(
            saved.body.fields[key] == value
            for key, value in timeline_fields(entry).items()
        )
        assert await admit(app.store, writer, scope, item, now) == receipt
        if entry.kind == Kind.INQUIRY:
            response = Incoming(
                reference="response",
                projection="Le registre a été produit.",
                notice=Notice(
                    kind=Kind.RESPONSE,
                    at=base,
                    available=base,
                    measures=("production",),
                    items=("Registre",),
                    request=receipt.act.event,
                    satisfies=(receipt.act.event,),
                ),
                history=(receipt.act,),
            )
            reply = await admit(app.store, writer, scope, response, now)
            assert await admit(app.store, writer, scope, response, now) == reply
            assert await admit(app.store, writer, scope, item, now) == receipt
            order = await cabinet.accept(
                graph, app.store, writer, scope, item, now
            )
            prefix = await cabinet.restore_history(
                app.store, scope, (order.instance_id,), now
            )
            assert prefix == (receipt.act,)
            confirmed = await cabinet.accept(
                graph,
                app.store,
                writer,
                scope,
                replace(response, history=prefix),
                now,
            )
            stored = await app.store.get(confirmed.instance_id)
            revision = Revision.model_validate_json(
                string(stored.body.fields, "argument")
            )
            assert not revision.calendar.deadlines
            identifiers = (order.instance_id, confirmed.instance_id)
            assert await cabinet.restore_history(
                app.store, scope, identifiers, now
            ) == (receipt.act, reply.act)
            with pytest.raises(ValueError):
                await cabinet.restore_history(
                    app.store, scope, identifiers[1:], now
                )
            assert (
                graph.roles
                == ["suivi-instance", "coordination", "procedure"] * 2
            )
            print(
                "E2E stage: private calendar resumed and truncated prefix rejected",
                flush=True,
            )
            history = (receipt.act, reply.act)
            print("E2E stage: request and response reread", flush=True)
        else:
            if entry.kind == Kind.JUDGMENT:
                before = graph.roles.copy()
                with pytest.raises(ValueError, match="submitted record"):
                    await cabinet.accept(
                        graph,
                        app.store,
                        writer,
                        scope,
                        replace(item, submitted=()),
                        now,
                    )
                for revision in (None, copy.revision + 1):
                    stale = tuple(
                        event.model_copy(
                            update={"court_copy_revision": revision}
                        )
                        if event.court_copy
                        else event
                        for event in history
                    )
                    with pytest.raises(ValueError, match="court copy"):
                        await cabinet.on_receipt(
                            graph,
                            app.store,
                            writer,
                            scope,
                            replace(receipt, history=stale),
                            now,
                        )
                assert graph.roles == before
                print(
                    "E2E stage: unpinned and mismatched filing revisions rejected",
                    flush=True,
                )
            review = await cabinet.accept(
                graph, app.store, writer, scope, item, now
            )
            if entry.kind == Kind.JUDGMENT:
                saved_review = await app.store.get(review.instance_id)
                final = Revision.model_validate_json(
                    string(saved_review.body.fields, "argument")
                )
                (answer,) = final.acknowledgments
                assert isinstance(answer, RemedyReply)
                answer.verify(projection, (lodged,))
                print(
                    "E2E stage: remedy excerpts reread from private position",
                    flush=True,
                )
            if entry.kind == Kind.FILING:
                submitted = (review.instance_id,)
            identifiers += (review.instance_id,)
            history += (receipt.act,)
        print(f"E2E stage: reread {entry.kind.value}", flush=True)
    restored = await cabinet.restore_history(app.store, scope, identifiers, now)
    assert restored == history
    assert [
        (act.court_copy, act.court_copy_revision)
        for act in restored
        if act.court_copy
    ] == [(copy.instance_id, copy.revision)]
    assert restored[-1].decision_revision == judgment.revision
    assert restored[-1].judgment_sections == sections
    assert graph.roles == [
        "suivi-instance",
        "coordination",
        "procedure",
    ] * 9 + ["suivi-instance", "coordination", "appel"]
    assert graph.hearing_conflicts == [
        item.kind == Kind.CANCEL_HEARING for item in restored
    ]
    print(
        "E2E stage: court PDF and decision reviewed across ten receipts",
        flush=True,
    )
    assert (await app.store.get(judgment.instance_id)).body.fields[
        "disposition"
    ] == "Article 1er. Rejet."


async def _exercise() -> None:
    async with (
        gateway_scenario(
            models=True,
            synthetic_legal=True,
            scribe_plugins=(
                "utils",
                "law",
                "contentieux_administratif",
            ),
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
        specialist = await install(
            "contentieux_administratif",
            "contentieux_administratif.algorithm.propose_evidence",
            session,
            http,
            workspace,
            foundation=base,
        )
        library = await _sources(session)
        scope = str(UUID(library.project))
        app = replace(
            specialist,
            project=True,
            workspace=scope,
            store=specialist.app.client(
                http,
                session.uploader_token,
                specialist.installation,
                scope,
                workspace_kind="project",
            ),
        )
        print("E2E stage: authorized sources ready", flush=True)
        owner_data = Owner(
            claimant="Association témoin",
            respondent="Commune fictive",
            court="Tribunal administratif de test",
            court_address="1 rue du Test",
            seat="2 rue du Test",
            claimant_representative="sa présidente",
            respondent_representative="son maire",
        )
        opened = await open_case(
            app,
            owner_data,
            "Recours en annulation",
            claimant_kind="legal_person",
            respondent_kind="legal_person",
        )
        prepared = await _instruct(app, library, opened)
        (approved,) = library.input_files
        (omitted,) = library.mail
        choices = Writer(app, [])
        local = frozenset((approved, omitted))
        reasons = ("Produire le refus reçu.", "Écarter le doublon privé.")
        scope_args = (opened.case, opened.proceeding, opened.claimant, local)
        for rejected in ((), ((approved, reasons[1]),), ((omitted, ""),)):
            with pytest.raises(ValueError):
                await choices.record_selection(
                    *scope_args, ((approved, reasons[0]),), rejected
                )
        assert not choices.saved
        await choices.record_selection(
            *scope_args, ((approved, reasons[0]),), ((omitted, reasons[1]),)
        )
        assert len(choices.saved) == 4
        print("E2E stage: independent propositions persisted", flush=True)
        mandate = (
            MandateItem("claim", "principal", "Contester le refus fictif."),
            MandateItem("other", "accessory", "Traiter le surplus."),
        )
        proposal = json.dumps(
            {
                "decisions": [
                    {
                        "key": item.key,
                        "outcome": "retain",
                        "request": str(index),
                        "reason": "Demande de contrôle conforme à la mission.",
                    }
                    for index, item in enumerate(mandate, 1)
                ],
                "narrative": "La décision du 4 mars refuse la demande [p1:1].",
                "captions": [
                    {
                        "source": "D01",
                        "title": "Refus du 4 mars 2026",
                        "production": "file",
                        "reason": "Identifier le refus reçu",
                    }
                ],
                "contested": "du refus fictif du 4 mars 2026",
                "decision_date": "2026-03-04",
                "events": [
                    {
                        "date": "2026-03-05",
                        "statement": "L’association reçoit le refus.",
                        "kind": "notification",
                        "channel": "courriel",
                        "receipt_on": "2026-03-05",
                        "status": "documented",
                        "rationale": "Le reçu porte la date de remise.",
                        "sources": ["D01", "M01"],
                    }
                ],
                "admissibility": {
                    "body": "La réception du refus le 5 mars 2026 est documentée [a1] [p1:1].",
                    "basis": ["LEGIARTI000000000123"],
                },
                "external": [],
                "ancillary": [],
                "grounds": [
                    {
                        "status": "weak",
                        "topic": topic,
                        "point": point,
                        "disposition": "retain" if point else "defer",
                        "conditions": "Date et contenu de la notification.",
                        "operance": "La règle régit le refus.",
                        "incidence": "L’exception changerait la solution.",
                        "gap": "Pièce complémentaire à rechercher.",
                        "against": ["D01"],
                        "argument": "Motivation à vérifier.",
                        "objection": "Dossier fictif incomplet.",
                        "sources": ["M01", "D01"],
                    }
                    for topic, point in (
                        ("admissibility", "admissibility:1"),
                        ("merits", "internal:1"),
                        ("procedure", ""),
                    )
                ],
                "internal": [
                    {
                        "heading": "Sur le motif retenu",
                        "body": "Document de contrôle interne. La pièce produite sert uniquement à contrôler la chaîne de génération [a1].",
                        "basis": ["LEGIARTI000000000123"],
                    }
                ],
                "relief": [
                    "d’annuler le refus fictif",
                    "de rejeter le surplus",
                ],
            }
        )
        draft = model_output(
            proposal,
            tuple(library.mail.values()),
            library.selected_documents,
            owner=owner_data,
            mandate=mandate,
            labels=prepared.labels,
            titles={library.selected_documents[0]: "scan_09"},
        )
        close_trial(library.budget, draft, documents=library.selected_documents)
        persistence_start = perf_counter()
        saved = await persist(
            app,
            draft,
            library,
            date(2026, 3, 6),
            opened=opened,
            research=prepared,
            proposal=require_json_object(proposal, "proposal"),
            page_counts={library.selected_documents[0]: 1},
            observed={"control"},
            review=review_decisions(
                require_json_object(proposal, "proposal"),
                mandate,
                prepared.labels,
            ),
        )
        print(
            f"E2E stage: dossier rows={len(saved.records)} ms={round((perf_counter() - persistence_start) * 1000)}",
            flush=True,
        )
        first, second, withdrawn = saved.position_ids
        assert set(saved.document_review) == {"admissibility:1", "internal:1"}
        assert saved.document_review["admissibility:1"] == {
            "outside_inventory": ["M01"],
            "elsewhere": [],
        }
        assert saved.document_review["internal:1"] == {
            "outside_inventory": ["M01"],
            "elsewhere": ["D01"],
        }
        linked = {
            row.body.roles["position"][0]
            for row in saved.records
            if row.definition.symbol == "CaseResearch"
        }
        assert first in linked and second in linked and withdrawn not in linked
        assert (
            sum(
                row.body.fields.get("relief") == draft.relief
                for row in saved.records
            )
            == 1
        )
        for row in saved.records:
            if row.instance_id in saved.position_ids:
                assert [a.field for a in row.body.assertions] == [
                    "argument",
                    "counterargument",
                ]
            if row.definition.symbol == "TimelineEntry":
                assert row.body.fields["kind"] == "notification"
        print("E2E stage: persisted independent control", flush=True)
        owner = await login_user(UPLOADER_ID)
        async with httpx.AsyncClient(
            verify=gateway_tls_context(), timeout=60, trust_env=False
        ) as fresh:
            reopened = app.app.client(
                fresh, owner, app.installation, scope, workspace_kind="project"
            )
            for reviewed in choices.saved:
                assert await reopened.get(reviewed.instance_id) == reviewed
            started = perf_counter()
            projection = await prepare_pleading(reopened, saved.selection)
            print(
                f"E2E stage: owner preview ms={round((perf_counter() - started) * 1000)}",
                flush=True,
            )
            for _ in range(2):
                started = perf_counter()
                repeated = await prepare_pleading(reopened, saved.selection)
                assert repeated == projection
                print(
                    f"E2E stage: fresh preview ms={round((perf_counter() - started) * 1000)}",
                    flush=True,
                )
            assert all(
                reason not in value
                for reason in reasons
                for value in projection.variables.values()
            )
            assert "son maire" in projection.variables["opponents"]
            assert "sa présidente" in projection.variables["quality"]
            assert projection.variables["facts"].startswith(
                "0|La décision du 4 mars refuse la demande"
            )
            assert projection.literal_body == saved.literal_body
            assert "evidence.review_required" in projection.review_issues
            # The decision is dated the fourth. Only the private message
            # documents receipt on the fifth. The owner must resolve the gap.
            (gap,) = projection.date_gaps(
                {(hashlib.sha256(_DECISION).hexdigest(), 1): _DECISION.decode()}
            )
            assert (gap.ground, gap.ordinal, gap.day) == (
                1,
                1,
                date(2026, 3, 5),
            )
            assert gap.reason == "not_located"
            assert gap.other_documents == frozenset(library.mail)
            assert all(
                key not in field
                for field in projection.variables.values()
                for key in gap.other_documents
            )
            print("E2E stage: private date discrepancy verified", flush=True)
            assert [proof.ground for proof in projection.proofs] == [0, 1, 2]
            assert "law.prose/1" in projection.literal_body
            assert "||N|LEGIARTI000000000123|" in projection.variables["body"]
            assert draft.exhibits[0].title == "Refus du 4 mars 2026"
            assert draft.exhibits[0].title in projection.variables["exhibits"]
            assert (
                projection.variables["address_intro"]
                == "dont le siège est situé"
            )
            assert "scan_09" not in projection.variables["exhibits"]
            assert projection.variables["relief"] == draft.relief
        await _recall(app, saved)
        output = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"]) / "control"
        output.mkdir(mode=0o700)
        await asyncio.to_thread(
            compile_pleading, dict(projection.variables), output
        )
        assert (output / "requete.pdf").is_file()
        assert len(list(output.glob("page-*.png"))) >= 2
        assert not (output / "journey.json").exists()
        await _procedural_acts(
            app, opened, library.project, output / "requete.pdf"
        )
        await _motion(app, opened, output / "motion")


def test_independent_project_projection() -> None:
    """A fixed test proposal checks persistence and rendering, never live authorship."""
    asyncio.run(_exercise())


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", "--tb=short"]
        )
    )
