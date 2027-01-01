"""Exercise an isolated historical stage with synthetic passages and no paid model."""

import asyncio
import hashlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from assertions import eventually
from business_library import require_rejection
from business_projection import verify_field_projection
from clients import UPLOADER_ID, GraphQLOperationError, gateway_tls_context
from galadril_plugin_runtime.instances import InstanceRejected
from galadril_plugin_sdk.instances import InstanceBody, InstanceSearch
from gateway_scenario import gateway_scenario
from gateway_scenario import require_nonempty_string_field as string
from historical_replay import Admission, Material, Mode, Packet, Scope
from historical_stage import stage_facts
from official_applications import ApplicationSession, install, official_catalog
from pengolo_library import execute_pengolo_object_mutation


async def _exercise(
    app: ApplicationSession, mode: Mode, marker: str, excluded: str
) -> tuple[str, str]:
    """Exercise both arms with identical docket and account but different grants."""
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
    packet = Packet(scope, (item,))
    pin = packet.digest()
    reads: list[str] = []

    def read(key: str) -> bytes:
        reads.append(key)
        return text

    def allowed(who: Scope, key: str) -> bool:
        return who == scope and key == item.key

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
    assert not await app.store.search(InstanceSearch(symbol="FactAssessment"))
    print(
        "E2E stage: changed scope and future material denied before access",
        flush=True,
    )
    (fact,) = await stage_facts(app, link, packet, pin, allowed, read)
    assert reads == ["record"]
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
    await verify_field_projection(app, fact, ("statement", "status"))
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
        assert not await app.store.search(
            InstanceSearch(symbol="FactAssessment")
        )
        print(
            "E2E stage: revoked fact absent from index and projection",
            flush=True,
        )
    finally:
        await app.scenario.spicedb.touch(grant)
    assert await lookup(marker) == {document}
    assert await app.store.get(fact.instance_id) == fact
    print("E2E stage: reauthorized revision and search restored", flush=True)
    return fact.instance_id, document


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
        assert original.workspace != enriched.workspace
        first, source = await _exercise(
            original, Mode.ORIGINAL, "Tramontane", "Mistral"
        )
        second, other = await _exercise(
            enriched, Mode.ENRICHED, "Mistral", "Tramontane"
        )
        assert source != other
        for app, local, foreign, query in (
            (original, first, second, "Mistral"),
            (enriched, second, first, "Tramontane"),
        ):
            with pytest.raises(InstanceRejected):
                await app.store.get(foreign)
            assert not await app.app.evidence(
                app.scenario, app.installation, app.selector, local, query
            )
            (row,) = await app.store.search(
                InstanceSearch(symbol="FactAssessment")
            )
            assert row.instance_id == local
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
