"""Exercise an isolated historical stage with synthetic passages and no paid model."""

import asyncio
import hashlib
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from assertions import eventually
from authentication import login_user
from business_library import require_rejection, verify_isolation
from business_persistence import Writer
from business_projection import verify_field_projection
from clients import (
    UPLOADER_ID,
    GraphQLOperationError,
    RelationshipSpec,
    gateway_tls_context,
)
from galadril_plugin_runtime.instances import InstanceRejected
from galadril_plugin_sdk.instances import Instance, InstanceBody, InstanceSearch
from galadril_plugins.contentieux_administratif.litigation.inquiry import (
    Inquiry,
)
from galadril_plugins.contentieux_administratif.litigation.research_graph import (
    record_inquiry,
)
from galadril_plugins.contentieux_administratif.research.piste_references import (
    OfficialVersion,
)
from galadril_plugins.contentieux_administratif.research.temporal import (
    Basis,
    TemporalReceipt,
)
from gateway_scenario import gateway_scenario, provision_document_contract
from gateway_scenario import require_nonempty_string_field as string
from historical_replay import (
    Admission,
    LegalWindow,
    Material,
    Mode,
    Packet,
    Scope,
)
from historical_stage import HistoricalLaw, check_transfer, stage_facts
from official_applications import ApplicationSession, install, official_catalog
from pengolo_library import execute_pengolo_object_mutation


async def _research(
    app: ApplicationSession,
    case: Instance,
    docket: Instance,
    link: Instance,
    scope: Scope,
    marker: str,
) -> None:
    """Consult historical law independently from case evidence and preserve receipts."""
    prior = scope.cutoff - timedelta(days=100)
    change = scope.cutoff - timedelta(days=20)
    text = f"Texte de contrôle {marker} applicable à la décision.".encode()
    current = b"Only in force at the time of writing."
    previous = OfficialVersion(
        identifier="LEGIARTI000000000123",
        label=f"Article 1 {marker}",
        start=prior.date(),
        end=change.date(),
    )
    later = OfficialVersion(
        identifier="LEGIARTI000000000124",
        label=f"Article 2 {marker}",
        start=change.date(),
        end=None,
    )

    def admit(
        key: str, body: bytes, version: OfficialVersion, day: date
    ) -> Admission:
        return Admission(
            scope,
            key,
            hashlib.sha256(body).hexdigest(),
            Material.AUTHORITY,
            scope.cutoff,
            "official archive",
            "reviewer",
            version=version.fingerprint(),
            law=LegalWindow(prior, version.start, version.end, day),
        )

    procedural_day = prior.date() + timedelta(days=3)
    entries = (
        admit("earlier", text, previous, prior.date()),
        admit("current", current, later, scope.cutoff.date()),
        admit("procedure", text, previous, procedural_day),
    )
    packet = Packet(scope, entries)
    pin = packet.digest()
    reads: list[str] = []
    grants = {"earlier", "current", "procedure"}

    def access(who: Scope, key: str) -> bool:
        return who == scope and key in grants

    def read(key: str) -> bytes:
        reads.append(key)
        return {"earlier": text, "current": current, "procedure": text}[key]

    def catalog(versions: tuple[OfficialVersion, ...]) -> HistoricalLaw:
        return HistoricalLaw(app, link, packet, pin, versions, access, read)

    with pytest.raises(PermissionError):
        catalog((later, previous, previous))
    book = catalog((previous, later, previous))
    assert await book.search(marker, prior.date()) == (previous,)
    assert await book.search(marker, scope.cutoff.date()) == (later,)
    assert not reads
    with pytest.raises(PermissionError):
        await book.consult(later.identifier, prior.date())
    assert not reads

    def inquiry(day: date) -> Inquiry:
        return Inquiry.model_validate(
            {
                "versions": [previous],
                "issues": [
                    {
                        "topic": topic,
                        "rule": "Règle fictive à vérifier",
                        "conditions": "Date de la décision",
                        "on": procedural_day
                        if topic == "admissibility"
                        else day,
                        "support": [],
                        "against": [],
                        "objection": "Vérifier le champ",
                        "gap": "Preuve manquante",
                        "authorities": [previous.identifier],
                    }
                    for topic in ("venue", "admissibility", "power", "merits")
                ],
            }
        )

    draft = inquiry(prior.date())
    decisions = {
        (n, previous.identifier): Basis(
            on=prior.date(), event="act", reason="Contrôle à la date initiale"
        )
        for n in range(1, 5)
    }
    decisions[2, previous.identifier] = Basis(
        on=procedural_day, event="procedure", reason="Date de notification"
    )
    with pytest.raises(PermissionError):
        await book.admit(draft, decisions)
    assert not await app.store.search(InstanceSearch(symbol="ResearchNote"))
    assert (
        await book.consult(previous.identifier, prior.date())
    ).text == text.decode()
    assert reads == ["earlier"]
    with pytest.raises(PermissionError):
        await book.admit(draft, decisions)
    with pytest.raises(PermissionError):
        await book.verify(previous, prior.date(), "b" * 64, "independent")
    await book.verify(previous, prior.date(), entries[0].digest, "independent")
    with pytest.raises(PermissionError):
        await book.admit(draft, {})
    with pytest.raises(PermissionError):
        await book.admit(inquiry(prior.date() + timedelta(days=1)), decisions)
    with pytest.raises(PermissionError):
        await book.admit(draft, decisions)
    await book.consult(previous.identifier, procedural_day)
    await book.verify(
        previous, procedural_day, entries[2].digest, "independent"
    )
    grants.remove("earlier")
    assert not await book.search(marker, prior.date())
    with pytest.raises(PermissionError):
        await book.admit(draft, decisions)
    with pytest.raises(PermissionError):
        await book.consult(previous.identifier, prior.date())
    assert reads == ["earlier", "procedure"]
    grants.add("earlier")
    grant = replace(app.grant(docket, "readers"), relation="writers")
    revision = await app.scenario.spicedb.delete_fenced(grant)
    try:
        assert not await app.scenario.spicedb.allowed_since(
            resource_type="gol_resource",
            resource_id=grant.resource_id,
            permission="read",
            user_id=UPLOADER_ID,
            minimum_revision=revision,
        )
        with pytest.raises(InstanceRejected):
            await book.search(marker, prior.date())
        with pytest.raises(InstanceRejected):
            await book.consult(previous.identifier, prior.date())
        with pytest.raises(InstanceRejected):
            await book.admit(draft, decisions)
        assert reads == ["earlier", "procedure"]
    finally:
        await app.scenario.spicedb.touch(grant)
    assert await book.search(marker, prior.date()) == (previous,)
    print(
        "E2E stage: proceeding revocation blocks prior law readings", flush=True
    )
    print(
        "E2E stage: dated lookup separates discovery from delivery and rechecks access",
        flush=True,
    )
    actor = await app.create(
        "Party", InstanceBody(fields={"name": "Partie témoin"})
    )
    admissions = await book.admit(draft, decisions)
    receipts = {
        r.reading.source.version.fingerprint(): r.digest() for r in admissions
    }
    assert set(receipts) == {previous.fingerprint()}
    record = await record_inquiry(
        Writer(app, []),
        case=case,
        proceeding=docket,
        claimant=actor,
        aliases={},
        inquiry=draft,
        observed=set(),
        consulted=receipts,
        temporal=admissions,
        day=scope.cutoff.date(),
    )
    note = record.notes[previous.identifier]
    assert note.body.fields["applicable_on"] == prior.date().isoformat()
    saved = await app.store.get(note.instance_id)
    proof = TemporalReceipt.model_validate_json(
        string(saved.body.fields, "hypothesis")
    )
    assert (proof,) == admissions and len(proof.uses) == 4
    assert proof.reading.checked_at and proof.reading.consulted_at
    assert proof.reading.cutoff == scope.cutoff
    assert {u.basis.on for u in proof.uses} == {prior.date(), procedural_day}
    assert (await record.recall(app.store, "q2"))[
        "on"
    ] == procedural_day.isoformat()
    assert proof.reading.checked_at > scope.cutoff
    assert (
        saved.body.fields["verified_on"]
        == proof.reading.checked_at.date().isoformat()
    )
    assert proof.digest() == receipts[previous.fingerprint()]
    assert (
        note.body.fields["source_version"]
        == f"{previous.start.isoformat()} | {previous.label}"
    )
    assert (await record.recall(app.store, "q1"))["authorities"] == [
        previous.identifier
    ]
    assert not await app.store.search(InstanceSearch(symbol="Exhibit"))
    grant = replace(app.grant(note, "readers"), relation="writers")
    revision = await app.scenario.spicedb.delete_fenced(grant)
    assert not await app.scenario.spicedb.allowed_since(
        resource_type="gol_resource",
        resource_id=grant.resource_id,
        permission="read",
        user_id=UPLOADER_ID,
        minimum_revision=revision,
    )
    with pytest.raises(InstanceRejected):
        await app.store.model_context(note.instance_id)
    with pytest.raises(InstanceRejected):
        await record.recall(app.store, "q1")
    print(
        "E2E stage: scoped research note revoked before recall and projection",
        flush=True,
    )


async def _exercise(
    app: ApplicationSession, mode: Mode, marker: str, excluded: str
) -> tuple[str, str, Instance, Instance, Instance, Scope]:
    """Exercise all arms with identical docket and account but different grants."""
    case = await app.create(
        "Case", InstanceBody(fields={"title": "Projet de contrôle"})
    )
    docket = await app.create(
        "Proceeding",
        InstanceBody(fields={"number": "260410", "procedure": "Contrôle"}),
    )
    link = await app.create(
        "CaseProceedings",
        InstanceBody(
            roles={
                "source": (case.instance_id,),
                "target": (docket.instance_id,),
            }
        ),
    )
    now = datetime(2025, 5, 5, 12, tzinfo=UTC)
    scope = Scope(
        app.scenario.tenant_id,
        UPLOADER_ID,
        app.workspace,
        docket.instance_id,
        "reply",
        now,
        mode,
    )
    enriched = mode is Mode.ENRICHED
    text = f"Une interruption {marker} figure à la page\u202f2.".encode()
    item = Admission(
        scope,
        "record",
        hashlib.sha256(text).hexdigest(),
        Material.ATTRIBUTION if enriched else Material.DOCUMENT,
        now,
        "reviewed receipt",
        "independent review",
        attribution="Collectivité" if enriched else "",
    )
    other_text = "Second extrait autorisé au même stade.".encode()
    companion = replace(
        item, key="other", digest=hashlib.sha256(other_text).hexdigest()
    )
    packet = Packet(scope, (item, companion))
    granted = {item.key, companion.key}
    pin = packet.digest()
    reads: list[str] = []

    def read(key: str) -> bytes:
        reads.append(key)
        return {item.key: text, companion.key: other_text}[key]

    def allowed(who: Scope, key: str) -> bool:
        return who == scope and key in granted

    for altered in (
        replace(item, available=now + timedelta(seconds=1)),
        replace(item, kind=Material.WITHHELD),
        replace(item, scope=replace(scope, stage="audit")),
        replace(item, scope=replace(scope, tenant=str(uuid4()))),
        replace(item, scope=replace(scope, cabinet=str(uuid4()))),
        replace(
            item,
            scope=replace(
                scope, mode=Mode.ORIGINAL if enriched else Mode.ENRICHED
            ),
        ),
        replace(item, scope=replace(scope, proceeding=str(uuid4()))),
    ):
        with pytest.raises(PermissionError):
            await stage_facts(
                app, link, Packet(altered.scope, (altered,)), pin, allowed, read
            )

    def source_only(_scope: Scope, key: str) -> bool:
        """Even a valid source grant does not authorize a different destination."""
        return key == item.key

    for wrong in (
        replace(scope, cabinet=str(uuid4())),
        replace(scope, tenant=str(uuid4())),
        replace(scope, proceeding=str(uuid4())),
    ):
        other = Packet(wrong, (replace(item, scope=wrong),))
        with pytest.raises(PermissionError):
            await stage_facts(
                app, link, other, other.digest(), source_only, read
            )
    assert not reads
    assert not await app.store.search(
        InstanceSearch(symbol="FactAssessment", limit=4)
    )
    print(
        "E2E stage: changed scope and future material denied before access",
        flush=True,
    )
    results = await stage_facts(app, link, packet, pin, allowed, read)
    fact, companion_fact = results
    assert reads == ["record", "other"]

    async def refresh() -> None:
        await check_transfer(app, link, packet, pin, allowed, results)

    with pytest.raises(PermissionError):
        await check_transfer(
            app, link, packet, pin, allowed, (companion_fact, fact)
        )

    def revoke(revoked: bool) -> None:
        if revoked:
            granted.remove(companion.key)
        else:
            granted.add(companion.key)

    assert fact.body.fields["status"] == (
        "alleged" if enriched else "documented"
    )
    prefix = (
        "Allégation (Collectivité) — "
        if enriched
        else "Extrait documentaire — "
    )
    assert fact.body.fields["statement"] == prefix + text.decode()
    assert "number" not in fact.body.fields
    (document,) = fact.body.documents
    assert not await app.store.search(InstanceSearch(symbol="Exhibit"))

    async def lookup(query: str) -> set[str]:
        return await app.app.evidence(
            app.scenario,
            app.installation,
            app.selector,
            fact.instance_id,
            query,
        )

    async def indexed() -> bool:
        found = await lookup(marker)
        if found and found != {document}:
            raise AssertionError("Unexpected document returned by search")
        return bool(found)

    await eventually(
        indexed,
        timeout_seconds=60,
        description="private passage indexed",
        abort_on=(AssertionError, GraphQLOperationError),
    )
    assert await lookup(marker) == {document}
    assert not await lookup(excluded)
    print(
        "E2E stage: reviewed passage searchable without formal production",
        flush=True,
    )
    await verify_field_projection(
        app,
        fact,
        ("statement", "status"),
        refresh=refresh,
        revoke_source=revoke,
    )
    await verify_field_projection(
        app, companion_fact, ("statement", "status"), refresh=refresh
    )
    print(
        "E2E stage: both approved passages delivered with exact digests",
        flush=True,
    )
    assert await lookup(marker) == {document}
    grant = replace(app.grant(fact, "readers"), relation="writers")
    revision = await app.scenario.spicedb.delete_fenced(grant)
    try:
        assert not await app.scenario.spicedb.allowed_since(
            resource_type="gol_resource",
            resource_id=grant.resource_id,
            permission="read",
            user_id=UPLOADER_ID,
            minimum_revision=revision,
        )
        with pytest.raises(InstanceRejected):
            await app.store.get(fact.instance_id)
        with pytest.raises(GraphQLOperationError) as denied:
            await lookup(marker)
        require_rejection(denied.value, "documentSearch")
        with pytest.raises(InstanceRejected):
            await app.store.model_context(fact.instance_id)
        with pytest.raises(InstanceRejected):
            await refresh()
        assert {
            row.instance_id
            for row in await app.store.search(
                InstanceSearch(symbol="FactAssessment", limit=4)
            )
        } == {companion_fact.instance_id}
        print(
            "E2E stage: revoked fact absent from index and projection",
            flush=True,
        )
    finally:
        await app.scenario.spicedb.touch(grant)
    assert await lookup(marker) == {document}
    assert await app.store.get(fact.instance_id) == fact
    print("E2E stage: reauthorized revision and search restored", flush=True)
    return fact.instance_id, document, case, docket, link, scope


async def _tenant_boundary(
    app: ApplicationSession, http: httpx.AsyncClient, fact: str, marker: str
) -> None:
    """Verify both directions with the same actor identifier and a warm private index."""
    tenant = "isolated_e2e_tenant"
    session = app.scenario
    foreign = await login_user(UPLOADER_ID, tenant)
    member = RelationshipSpec("tenant", tenant, "member", "user", UPLOADER_ID)
    bootstrap = replace(member, relation="administrator")
    await session.spicedb.touch(member, bootstrap)
    try:
        await provision_document_contract(
            session.gateway, session.spicedb, foreign, tenant
        )
    finally:
        await session.spicedb.delete_fenced(bootstrap)
    assert not await session.gateway.gol_authoring_ready(foreign)
    await verify_isolation(session, tenant, foreign)
    print(
        "E2E stage: secondary owner retained independent index access",
        flush=True,
    )
    other = replace(session, tenant_id=tenant, uploader_token=foreign)
    isolated = app.app.client(
        http,
        foreign,
        app.installation,
        app.workspace,
        tenant_id=tenant,
        workspace_kind="project",
    )
    for identifier in (fact, str(uuid4())):
        with pytest.raises(InstanceRejected):
            await isolated.get(identifier)
        with pytest.raises(InstanceRejected):
            await isolated.model_context(identifier)
        with pytest.raises(GraphQLOperationError) as denied:
            await app.app.evidence(
                other, app.installation, app.selector, identifier, marker
            )
        denied.value.require_search_rejection()
    assert await app.store.get(fact)
    assert await app.app.evidence(
        session, app.installation, app.selector, fact, marker
    )
    print(
        "E2E stage: second tenant denied historical reads, projection and indexed search",
        flush=True,
    )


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
        law = await install(
            "law", "law.algorithm.open_case", session, http, workspace
        )
        admin = await install(
            "contentieux_administratif",
            "contentieux_administratif.algorithm.propose_evidence",
            session,
            http,
            workspace,
            foundation=law,
        )

        async def project_session(mode: Mode) -> ApplicationSession:
            project = await execute_pengolo_object_mutation(
                session.gateway,
                "savePengoloProject",
                {
                    "name": f"Projet isolé {mode.name}",
                    "icon": "folder",
                    "color": "#d97706",
                    "shared": False,
                    "roles": [],
                    "contextMode": "project",
                },
            )
            key = str(UUID(string(project, "id")))
            return replace(
                admin,
                project=True,
                workspace=key,
                store=admin.app.client(
                    http,
                    session.uploader_token,
                    admin.installation,
                    key,
                    tenant_id=session.tenant_id,
                    workspace_kind="project",
                ),
            )

        original = await project_session(Mode.ORIGINAL)
        enriched = await project_session(Mode.ENRICHED)
        public = await project_session(Mode.PUBLIC)
        assert (
            len({original.workspace, enriched.workspace, public.workspace}) == 3
        )
        first, source, case, docket, link, scope = await _exercise(
            original, Mode.ORIGINAL, "Tramontane", "Mistral"
        )
        (
            second,
            other,
            other_case,
            other_docket,
            other_link,
            other_scope,
        ) = await _exercise(enriched, Mode.ENRICHED, "Mistral", "Tramontane")
        third, supplement, *_ = await _exercise(
            public, Mode.PUBLIC, "Alizé", "Tramontane"
        )
        assert len({source, other, supplement}) == 3
        for app, local, foreign, query in (
            (original, first, second, "Mistral"),
            (enriched, second, first, "Tramontane"),
            (public, third, first, "Tramontane"),
            (public, third, second, "Mistral"),
            (original, first, third, "Alizé"),
            (enriched, second, third, "Alizé"),
        ):
            with pytest.raises(InstanceRejected):
                await app.store.get(foreign)
            assert not await app.app.evidence(
                app.scenario, app.installation, app.selector, local, query
            )
            rows = await app.store.search(
                InstanceSearch(symbol="FactAssessment", limit=4)
            )
            assert (
                len(rows) == 2
                and local in {row.instance_id for row in rows}
                and foreign not in {row.instance_id for row in rows}
            )
        await _tenant_boundary(original, http, first, "Tramontane")
        await _research(original, case, docket, link, scope, "Tramontane")
        await _research(
            enriched,
            other_case,
            other_docket,
            other_link,
            other_scope,
            "Mistral",
        )
        print(
            "E2E stage: independent projects confirmed under one account",
            flush=True,
        )


def test_historical_stage() -> None:
    """Check materialization and revocation without mounting either case archive."""
    asyncio.run(_run())


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", "--tb=short"]
        )
    )
