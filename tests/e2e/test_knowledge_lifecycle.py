"""Publish native GOL rules and exercise the real authorized proof lifecycle."""

import asyncio
import base64
import hashlib
import json
from dataclasses import dataclass
from uuid import uuid4

import httpx
import psycopg
import pytest
from assertions import eventually, require_json_object, require_mapping
from authentication import browser_cookie_snapshot
from browser import run_browser_suite
from business_library import require_rejection
from clients import (
    POSTGRES_DSN,
    TENANT_ID,
    UPLOADER_ID,
    GraphQLOperationError,
    RelationshipSpec,
    authenticated_token,
    gateway_tls_context,
)
from galadril_plugin_runtime.instances import GatewayInstances, InstanceRejected
from galadril_plugin_sdk.instances import (
    DefinitionPin,
    Instance,
    InstanceBody,
    InstanceCommit,
)
from galadril_plugin_sdk.knowledge import (
    KnowledgeQuery,
    KnowledgeResult,
    Observation,
    Observations,
)
from galadril_vision.knowledge import certify_proposal
from gateway_scenario import GatewayScenario, gateway_scenario
from gol_authoring import publish_gol_source
from paths.paths_host import (
    CAPABILITY,
    VERSION,
    approved_catalog,
    business_context,
    ontology_source,
    propose,
)
from pengolo import (
    GenerationFailure,
    completed_pengolo_generation,
    read_pengolo_events,
)
from pengolo_library import execute_pengolo_object_mutation
from plugin_application import (
    PluginApplication,
    grant_project,
    grant_source,
    resource_id,
)

pytestmark = pytest.mark.anyio
_OTHER = "isolated_e2e_tenant"
_QUERY = KnowledgeQuery(
    program="Paths", predicate="Reach", arguments=("A", "C")
)


@pytest.fixture
def anyio_backend() -> str:
    """Gateway and the operator probes use the asyncio runtime."""
    return "asyncio"


def _edge(start: str, end: str, *, refuted: bool = False) -> Observation:
    return Observation(
        predicate="Edge", arguments=(start, end), refuted=refuted
    )


async def _check_journal() -> None:
    """Require one durable publication per cut and a private reverse index."""
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        await db.execute("SET TRANSACTION READ ONLY")
        cursor = await db.execute(
            """
            SELECT count(*), count(DISTINCT j.domain_key),
                   max(j.position), bool_and(a.known_at >= r.proof_recorded_at),
                   bool_and(r.proof_recorded_at >= j.recorded_at),
                   bool_and(EXISTS (
                     SELECT FROM eskg.posting p WHERE p.tenant=j.tenant
                     AND p.domain_key=j.domain_key AND p.position=j.position))
            FROM eskg.journal j JOIN eskg.activation a USING (tenant,domain_key,position)
            JOIN eskg.result r USING (tenant,domain_key,position)
            WHERE j.tenant=%s
            """,
            (TENANT_ID,),
        )
        assert await cursor.fetchone() == (1, 1, 1, True, True, True)
        await db.execute("SET LOCAL ROLE galadril_app")
        cursor = await db.execute("SELECT count(*) FROM eskg.journal")
        assert await cursor.fetchone() == (0,)


async def _rotate_component() -> None:
    """Fence only the five-position corrected component in this disposable database."""
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        cursor = await db.execute(
            """UPDATE eskg.frontier SET epoch=epoch+1
               WHERE tenant=%s AND position=5 AND epoch=1
               RETURNING domain_key""",
            (TENANT_ID,),
        )
        (component,) = await cursor.fetchall()
        cursor = await db.execute(
            """SELECT array_agg(position ORDER BY position),
                      count(DISTINCT anchor), bool_and(previous IS NULL OR known_at>=previous)
               FROM (SELECT position,anchor,known_at,lag(known_at) OVER (ORDER BY position) AS previous
                     FROM eskg.activation WHERE tenant=%s AND domain_key=%s) AS chain""",
            (TENANT_ID, component[0]),
        )
        assert await cursor.fetchone() == ([1, 2, 3, 4, 5], 5, True)
        cursor = await db.execute(
            "SELECT count(*) FROM eskg.pending WHERE tenant=%s", (TENANT_ID,)
        )
        assert await cursor.fetchone() == (0,)


@dataclass(frozen=True, slots=True)
class _Graph:
    scenario: GatewayScenario
    app: PluginApplication
    store: GatewayInstances
    installation: str
    release: str
    workspace: str
    instance: str
    definition: DefinitionPin

    async def replace(
        self,
        rows: tuple[Observation, ...],
        previous: KnowledgeResult | None = None,
    ) -> tuple[Instance, KnowledgeResult]:
        """Run the packaged worker without credentials and review its proposal."""
        source = Observations(rows=rows)
        output = await asyncio.to_thread(propose, source, self.release)
        revision = 0 if previous is None else int(previous.revision)
        command = InstanceCommit(
            instance_id=self.instance,
            request_id=str(uuid4()),
            definition=self.definition,
            expected_revision=revision,
            body=InstanceBody(fields={"observations": source.field_value()}),
        )
        result = await certify_proposal(
            self.store,
            output,
            output_key="graph",
            approved=command,
            query=_QUERY,
            previous_proof=None if previous is None else previous.proof,
        )
        row = await self.store.get(self.instance)
        assert row.body == command.body
        assert row.revision == revision + 1 == int(result.revision)
        assert row.definition == self.definition
        assert base64.urlsafe_b64decode(
            result.certificate + "=" * (-len(result.certificate) % 4)
        ).startswith(b"GOLE\x01")
        replay = await self.store.knowledge(row, _QUERY, proof=result.proof)
        assert replay == result
        if previous is not None:
            assert previous.certificate != result.certificate
            await self.denied(previous.proof)
            recomputed = await self.store.knowledge(row, _QUERY)
            assert result.certificate == recomputed.certificate
            assert result.status == recomputed.status
        return row, result

    async def denied(
        self,
        proof: str | None,
        *,
        token: str | None = None,
        workspace: str | None = None,
        target: str = "C",
        expected_revision: str | None = None,
    ) -> None:
        """Distinguish field denial from a network failure or unknown conclusion."""
        request = {
            "operation": "knowledge",
            "instance_id": self.instance,
            "program": "Paths",
            "predicate": "Reach",
            "arguments": ["A", target],
        }
        if expected_revision is not None:
            request["expected_revision"] = expected_revision
        if proof is not None:
            request["proof"] = proof
        with pytest.raises(GraphQLOperationError) as rejected:
            await self.scenario.gateway.execute(
                token or self.scenario.uploader_token,
                """
                query Recover($capability:String!, $version:String!, $revision:String!,
                  $workspace:String!, $request:JSON!) {
                    pluginContext(capabilityId:$capability, version:$version,
                      revision:$revision, workspaceId:$workspace, request:$request)
                }
                """,
                {
                    "capability": CAPABILITY,
                    "version": VERSION,
                    "revision": self.installation,
                    "workspace": workspace or self.workspace,
                    "request": json.dumps(request),
                },
            )
        rejected.value.require_forbidden(("pluginContext",))

    async def require_revocation(
        self, row: Instance, answer: KnowledgeResult
    ) -> None:
        """Remove the only object grant while keeping the signed proof and source."""
        key = resource_id(
            self.installation, self.workspace, self.instance, self.definition
        )
        writer = RelationshipSpec(
            "gol_resource", key, "writers", "user", UPLOADER_ID
        )
        await self.scenario.spicedb.delete(writer)
        assert not await self.scenario.spicedb.allowed(
            resource_type="gol_resource",
            resource_id=key,
            permission="read",
            user_id=UPLOADER_ID,
        )
        await self.denied(None)
        await self.denied(answer.proof)
        await self.scenario.spicedb.touch(writer)
        assert (
            await self.store.knowledge(row, _QUERY, proof=answer.proof)
            == answer
        )


async def _install(
    scenario: GatewayScenario, http: httpx.AsyncClient
) -> _Graph:
    app = PluginApplication(CAPABILITY, VERSION, business_context())
    installation, release = await app.activate(scenario, "ACTIVE")
    publication = await publish_gol_source(
        scenario.gateway,
        scenario.uploader_token,
        app.context.ontology_id,
        ontology_source(),
    )
    await grant_project(scenario, installation)
    await grant_source(scenario, installation)
    workspace = str(uuid4())
    store = app.client(http, scenario.uploader_token, installation, workspace)
    pin = (await store.describe("Graph")).definition
    assert pin.generation == publication.generation
    assert pin.source_revision == publication.source_revision
    instance = await app.reserve(scenario, installation, workspace, "Graph")
    return _Graph(
        scenario, app, store, installation, release, workspace, instance, pin
    )


async def _transfer(graph: _Graph, row: Instance) -> None:
    """Compare the exact provider payload and revoke access to the completed turn."""
    session = graph.scenario
    resource = resource_id(
        graph.installation, graph.workspace, graph.instance, graph.definition
    )
    reader = RelationshipSpec(
        "gol_resource", resource, "readers", "user", UPLOADER_ID
    )

    async def send(alias: str = "canReach") -> dict[str, object]:
        return await execute_pengolo_object_mutation(
            session.gateway,
            "sendPengolo",
            {
                "idempotencyKey": str(uuid4()),
                "modelAlias": "fixture",
                "temporary": True,
                "prompt": json.dumps(
                    {
                        "entity_id": "unused",
                        "causal_entity_id": "unused",
                        "question": "Check the conclusion",
                        "fact_receipt": True,
                    }
                ),
                "pluginContext": {
                    "capabilityId": CAPABILITY,
                    "version": VERSION,
                    "revision": graph.installation,
                    "workspaceId": graph.workspace,
                    "instanceId": row.instance_id,
                    "facts": {
                        "selectedFields": [alias],
                        "deduction": True,
                        "consent": True,
                        "expectedRevision": row.revision,
                        "expectedDigest": row.definition.sha256,
                    },
                },
            },
        )

    with pytest.raises(GraphQLOperationError) as denied:
        await send()
    require_rejection(denied.value, "sendPengolo")
    await session.spicedb.touch(reader)
    try:
        with pytest.raises(GraphQLOperationError) as forged:
            await send("observations")
        require_rejection(forged.value, "sendPengolo")
        sent = await send()
        identifier = require_mapping(sent.get("generation"), "generation").get(
            "id"
        )
        assert isinstance(identifier, str)

        async def response() -> dict[str, object]:
            await asyncio.sleep(3)
            return await completed_pengolo_generation(
                session.gateway, identifier, temporary=True
            )

        page = await eventually(
            response,
            timeout_seconds=210,
            description="Consent for a single ESKG status",
            abort_on=(GenerationFailure, GraphQLOperationError),
        )
        text = require_mapping(page.get("message"), "message").get("text")
        assert isinstance(text, str)
        expected = json.dumps(
            {
                "revision": row.revision,
                "conclusion": {"canReach": "conflicting"},
            }
        )
        assert require_json_object(text, "conclusion receipt") == {
            "facts": hashlib.sha256(expected.encode()).hexdigest()
        }
    finally:
        await session.spicedb.delete(reader)
    with pytest.raises(GraphQLOperationError) as revoked:
        await read_pengolo_events(session.gateway, identifier, temporary=True)
    require_rejection(revoked.value, "pengoloEvents")


async def _check_unsettled_replay(
    graph: _Graph, row: Instance, initial: KnowledgeResult
) -> None:
    """Withhold both replay and recomputation during simulated custody loss."""
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        inserted = await db.execute(
            """
            INSERT INTO eskg.journal
            SELECT tenant, domain_key, 3, actor, 'unpaired', 'unpaired',
                   envelope, digest, recorded_at, recording
            FROM eskg.journal WHERE tenant=%s AND position=1
            """,
            (TENANT_ID,),
        )
        assert inserted.rowcount == 1
    try:
        await graph.denied(initial.proof)
        await graph.denied(None)
    finally:
        async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
            removed = await db.execute(
                """
                DELETE FROM eskg.journal
                WHERE tenant=%s AND position=3 AND request_key='unpaired'
                """,
                (TENANT_ID,),
            )
            assert removed.rowcount == 1
    assert (
        await graph.store.knowledge(row, _QUERY, proof=initial.proof) == initial
    )
    await _check_journal()


async def _corrections(graph: _Graph) -> None:
    """Compare every maintained closure with a fresh proof and reject stale locators."""
    cycle = (_edge("A", "B"), _edge("B", "A"))
    primary = (*cycle, _edge("B", "C"))
    alternate = (_edge("A", "D"), _edge("D", "C"))
    negative = _edge("A", "C", refuted=True)
    first, initial = await graph.replace((*primary, *alternate))
    assert initial.status == "supported"
    await graph.denied(None, expected_revision="2")
    await _check_journal()
    await _check_unsettled_replay(graph, first, initial)
    second, retained = await graph.replace(primary, initial)
    assert retained.status == "supported"
    # The predecessor is historical now. It can still authenticate a retry
    # of the same correction without being released as the current result.
    retry = await graph.store.knowledge(
        second, _QUERY, previous_proof=initial.proof
    )
    assert retry.status == retained.status
    assert retry.certificate == retained.certificate
    await graph.denied(initial.proof)
    row, both = await graph.replace((*primary, negative), retained)
    assert both.status == "conflicting"
    unrelated = KnowledgeQuery(
        program="Paths", predicate="Reach", arguments=("C", "A")
    )
    assert (await graph.store.knowledge(row, unrelated)).status == "unknown"
    await graph.denied(both.proof, target="B")
    await graph.scenario.environment.restart_upload_gateway()
    await eventually(
        lambda: graph.scenario.gateway.gol_authoring_ready(
            graph.scenario.uploader_token
        ),
        timeout_seconds=90.0,
        description="Gateway after persisted knowledge recovery",
    )
    assert await graph.store.knowledge(row, _QUERY, proof=both.proof) == both
    await run_browser_suite(
        "knowledge-live.spec.ts",
        {
            "cookies": browser_cookie_snapshot(UPLOADER_ID, TENANT_ID),
            "workspace": graph.workspace,
            "activation": graph.installation,
            "instance": row.instance_id,
            "revision": str(row.revision),
            "certificateDigest": hashlib.sha256(
                both.certificate.encode("ascii")
            ).hexdigest(),
        },
    )
    await _transfer(graph, row)
    await graph.require_revocation(row, both)

    # The remaining A-B cycle cannot support either conclusion about C.
    _, refuted = await graph.replace((*cycle, negative), both)
    assert refuted.status == "refuted"
    _, unknown = await graph.replace((), refuted)
    assert unknown.status == "unknown"
    await graph.denied(unknown.proof, token=graph.scenario.outsider_token)
    await graph.denied(unknown.proof, workspace=str(uuid4()))
    await graph.denied(
        unknown.proof, token=authenticated_token(UPLOADER_ID, tenant_id=_OTHER)
    )
    changed = "A" if unknown.proof[0] != "A" else "B"
    await graph.denied(changed + unknown.proof[1:])
    with pytest.raises(InstanceRejected):
        await graph.store.model_context(graph.instance)
    await _rotate_component()
    await graph.denied(unknown.proof)
    # A new computation is independent of the fenced predecessor.
    assert (
        await graph.store.knowledge(
            await graph.store.get(graph.instance), _QUERY
        )
    ).status == "unknown"
    await graph.app.activate(graph.scenario, "REVOKED", graph.installation)
    await graph.denied(unknown.proof)
    await graph.denied(None)


async def test_native_knowledge_lifecycle() -> None:
    """Exercise Registry, Gateway, approval, durable history and live authority."""
    async with (
        gateway_scenario(
            models=True,
            approved_catalog=approved_catalog(),
            tenant_aliases=(_OTHER,),
        ) as scenario,
        httpx.AsyncClient(
            verify=gateway_tls_context(), timeout=60, trust_env=False
        ) as http,
    ):
        await scenario.spicedb.touch(
            *(
                RelationshipSpec("tenant", _OTHER, role, "user", UPLOADER_ID)
                for role in ("member", "administrator")
            )
        )
        graph = await _install(scenario, http)
        await _corrections(graph)


if __name__ == "__main__":
    raise SystemExit(
        pytest.main([__file__, "--import-mode=importlib", "--capture=no"])
    )
