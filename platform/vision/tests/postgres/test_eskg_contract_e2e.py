"""Validate ESKG provenance and tenant transactions on PostgreSQL with AGE."""

from __future__ import annotations

import asyncio
import json
import re
import sys
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Never
from uuid import uuid4

import pytest
from galadril_ontology import (
    AuthorizedSymbol,
    GolEffect,
    GolLease,
    GolRequest,
    GolRuntimeManager,
    GolSymbolKind,
    scoped_instance_id,
)
from galadril_vision.common.config import PostgresConnectorConfig
from galadril_vision.common.eskg import GolReference
from galadril_vision.common.exceptions import GraphOperationError
from galadril_vision.common.types import (
    EntityEmbedding,
    EventRecord,
    EventType,
    GraphEdge,
    GraphVertex,
)
from galadril_vision.compute.tasks import (
    PostgresRuntimeState,
    PostgresStores,
    sink_to_db_batch,
)
from galadril_vision.connectors.postgres.client import PostgresClient
from galadril_vision.connectors.postgres.fence import ExecutionFence
from galadril_vision.connectors.postgres.graph import GraphStore
from galadril_vision.connectors.postgres.vector import VectorStore
from psycopg import sql
from pydantic import TypeAdapter
from testcontainers.community.postgres import PostgresContainer


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_eskg_structural_contract_on_age(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    @asynccontextmanager
    async def admitted_effect(**kwargs: object) -> AsyncGenerator[str, None]:
        yield "fixture-receipt"

    # This integration test exercises AGE storage, with a trusted test permit
    # in place of Gateway. Worker admission is tested independently.
    for scope in ("protected_gol_effect", "protected_gol_state_effect"):
        monkeypatch.setattr(
            f"galadril_vision.connectors.postgres.graph.{scope}",
            admitted_effect,
        )
    container = (
        PostgresContainer(
            "ghcr.io/aeluin-technologies/galadril-database:latest",
            username="postgres",
            password="postgres",
            dbname="postgres",
            driver=None,
        )
        .with_env("GALADRIL_APP_PASSWORD", "vision_contract")
        .with_command(
            "postgres -c listen_addresses=* "
            "-c shared_preload_libraries=timescaledb,age,pg_cron,pg_stat_statements,pg_wait_sampling,pg_textsearch"
        )
    )
    await asyncio.to_thread(container.start)
    config = PostgresConnectorConfig(
        database="postgres",
        host=f"{container.get_container_host_ip()}:{container.get_exposed_port(5432)}",
        user="galadril_app",
        password="vision_contract",
        graph_name="eskg_contract",
        min_connections=1,
        max_connections=2,
    )
    client = PostgresClient(config)
    try:
        await client.connect(initialize_database_infrastructure=True)
        async with client.tenant_connection("tenant-a") as connection:
            await connection.execute("DROP INDEX idx_eskg_document_evidence")
        for _ in range(2):
            await client.close()
            await client.connect(initialize_database_infrastructure=True)
        async with client.tenant_connection("tenant-a") as connection:
            cursor = await connection.execute(
                "SELECT indexdef FROM pg_indexes WHERE indexname='idx_eskg_document_evidence'"
            )
            index_row: tuple[object, ...] | None = await cursor.fetchone()
            assert index_row is not None
            (definition,) = index_row
            assert isinstance(definition, str)
            assert "gin" in definition and "document_evidence" in definition
        store = GraphStore(client, config)
        reference = GolReference(
            tenant_id="tenant-a",
            ontology_id="operations",
            ontology_version="1.0.0",
            source_revision="a" * 32,
            generation_id="c" * 32,
            symbol_key="operations::Person",
            symbol_kind=GolSymbolKind.ENTITY,
        )
        entity = GraphVertex(
            "evt_entity",
            "Entity",
            "tenant-a",
            properties={"gol_value": {"name": "Fixture"}},
            ontology_ref=reference,
        )
        event = EventRecord(
            event_id="opaque-event",
            tenant_id="tenant-a",
            event_type=EventType.TRANSACTION,
            timestamp=datetime(2026, 10, 5, tzinfo=UTC),
        )
        await store.ensure_vertex(entity)
        await store.ensure_vertex(entity)
        await store.insert_event(event)
        concurrent = await asyncio.gather(
            store.ensure_vertex(
                GraphVertex("concurrent", "Entity", "tenant-a")
            ),
            store.ensure_vertex(GraphVertex("concurrent", "Event", "tenant-a")),
            return_exceptions=True,
        )
        assert sum(result is None for result in concurrent) == 1
        assert (
            sum(
                isinstance(result, GraphOperationError) for result in concurrent
            )
            == 1
        )
        await store.create_edge(
            GraphEdge("evt_entity", "opaque-event", "DERIVED_FROM", "tenant-a")
        )
        await store.create_edge(
            GraphEdge("opaque-event", "evt_entity", "OCCUR", "tenant-a")
        )
        with pytest.raises(GraphOperationError, match="endpoints"):
            await store.create_edge(
                GraphEdge("evt_entity", "opaque-event", "TRIGGERS", "tenant-a")
            )
        with pytest.raises(GraphOperationError, match="endpoints"):
            await store.create_edge(
                GraphEdge(
                    "opaque-event", "evt_entity", "DERIVED_FROM", "tenant-a"
                )
            )
        with pytest.raises(GraphOperationError, match="endpoints"):
            await store.create_edge(
                GraphEdge("evt_entity", "missing", "DERIVED_FROM", "tenant-a")
            )
        with pytest.raises(GraphOperationError, match="conflict"):
            await store.ensure_vertex(
                replace(entity, label="State", ontology_ref=None)
            )
        with pytest.raises(GraphOperationError, match="conflict"):
            await store.ensure_vertex(
                replace(
                    entity,
                    ontology_ref=reference.model_copy(
                        update={"generation_id": "b" * 32}
                    ),
                )
            )
        assert await store.get_event_ids_for_entities(
            [entity.vertex_id],
            event.timestamp - timedelta(seconds=1),
            event.timestamp + timedelta(seconds=1),
            10,
            ("OCCUR",),
            "tenant-a",
        ) == ["opaque-event"]
        assert await store.get_entity_k_hop_neighbors(
            entity.vertex_id,
            1,
            1,
            10,
            ["OCCUR"],
            "tenant-a",
        ) == ["opaque-event"]
        assert (
            await store.get_entity_k_hop_neighbors(
                entity.vertex_id,
                1,
                1,
                10,
                ["OCCUR"],
                "tenant-b",
            )
            == []
        )
        for vertex_id, kind in (
            ("hop-root", "State"),
            ("hop-event-b", "Event"),
            ("hop-event-a", "Event"),
            ("hop-state-c", "State"),
            ("hop-state-a", "State"),
            ("hop-state-b", "State"),
        ):
            await store.ensure_vertex(GraphVertex(vertex_id, kind, "tenant-a"))
        for source, target, relation in (
            ("hop-root", "hop-event-b", "TRIGGERS"),
            ("hop-root", "hop-event-a", "TRIGGERS"),
            ("hop-event-b", "hop-state-c", "LEADS_TO"),
            ("hop-event-b", "hop-state-a", "LEADS_TO"),
            ("hop-event-a", "hop-state-b", "LEADS_TO"),
        ):
            await store.create_edge(
                GraphEdge(source, target, relation, "tenant-a")
            )

        relations = ["TRIGGERS", "LEADS_TO"]
        assert await store.get_entity_k_hop_neighbors(
            "hop-root", 1, 2, 3, relations, "tenant-a"
        ) == ["hop-event-a", "hop-event-b", "hop-state-a"]
        assert await store.get_entity_k_hop_neighbors(
            "hop-root", 2, 2, 3, relations, "tenant-a"
        ) == ["hop-state-a", "hop-state-b", "hop-state-c"]
        assert not await store.get_entity_k_hop_neighbors(
            "hop-root", 1, 2, 3, relations, "tenant-b"
        )

        observations = await store.get_relationship_observations(
            [entity.vertex_id, event.event_id],
            ("DERIVED_FROM", "OCCUR"),
            "tenant-a",
        )
        assert {
            (source, target, relation)
            for source, target, relation, _ in observations
        } == {
            (entity.vertex_id, event.event_id, "DERIVED_FROM"),
            (event.event_id, entity.vertex_id, "OCCUR"),
        }
        assert all(
            properties == {"tenant_id": "tenant-a"}
            for _, _, _, properties in observations
        )
        bucket_entity = GraphVertex("bucket-entity", "Entity", "tenant-a")
        await store.ensure_vertex(bucket_entity)
        window_end = event.timestamp + timedelta(minutes=1)
        for index in range(30):
            timestamp = (
                window_end - timedelta(seconds=30 - index)
                if index < 29
                else window_end + timedelta(microseconds=500000)
            )
            observation = EventRecord(
                event_id=f"bucket-event-{index}",
                tenant_id="tenant-a",
                event_type=EventType.OBSERVATION,
                timestamp=timestamp,
            )
            await store.insert_event(observation)
            await store.create_edge(
                GraphEdge(
                    bucket_entity.vertex_id,
                    observation.event_id,
                    "APPEARS_IN",
                    "tenant-a",
                )
            )
        for boundary, expected_count in (
            (window_end, 29),
            (window_end + timedelta(seconds=1), 30),
        ):
            selected = await store.get_event_ids_for_entities(
                [bucket_entity.vertex_id],
                window_end - timedelta(minutes=1),
                boundary,
                64,
                ("APPEARS_IN",),
                "tenant-a",
            )
            assert len(selected) == expected_count
        await _check_embedding_transaction(
            client, config, monkeypatch, tmp_path
        )
        monkeypatch.undo()
        await _check_sink_fanout(client, config)
    finally:
        await client.close()
        await asyncio.to_thread(container.stop)


class _SinkPermitGateway:
    """Supply scoped permits while all PostgreSQL and AGE operations run normally."""

    async def open(self, request: GolRequest, admission: str) -> GolLease:
        assert admission == "sink-admission"
        return GolLease(
            tenantId=request.tenant_id,
            ontologyId="operations",
            ontologyVersion="1.0.0",
            sourceRevision="a" * 32,
            generationId="c" * 32,
            contextId="sink-context",
            symbols=tuple(
                AuthorizedSymbol(
                    key=f"operations::{name}",
                    name=name,
                    kind=kind,
                    version="1.0.0",
                )
                for name, kind in (
                    ("Person", GolSymbolKind.ENTITY),
                    ("Observation", GolSymbolKind.ENTITY),
                    ("Observed", GolSymbolKind.RELATION),
                    ("State", GolSymbolKind.FIELD),
                    ("Embedding", GolSymbolKind.FIELD),
                )
            ),
        )

    @asynccontextmanager
    async def protected(
        self,
        request: GolRequest,
        selected: GolLease,
        admission: str,
        *,
        effects: Sequence[GolEffect],
    ) -> AsyncGenerator[tuple[str | None, ...]]:
        assert request.tenant_id == selected.tenant_id == "tenant-a"
        assert admission == "sink-admission"
        assert len(effects) == 5
        yield tuple(f"sink-receipt-{index}" for index in range(len(effects)))

    async def resume(self, *_args: object, **_kwargs: object) -> Never:
        raise AssertionError("Unexpected lineage resumption")

    def authorized_reads(self, *_args: object, **_kwargs: object) -> Never:
        raise AssertionError("Unexpected state read")


async def _check_sink_fanout(
    client: PostgresClient,
    config: PostgresConnectorConfig,
) -> None:
    """Two fenced AGE projections must leave both entity grants pending."""
    tenant_id = "tenant-a"
    source = "raw:tenant-a/sink-input"
    revision = "d" * 32
    pipeline = f"{tenant_id}/pipeline/{revision}"
    record_id = "fanout-record"
    request = GolRequest(
        tenantId=tenant_id,
        pipelineId="pipeline",
        pipelineRevisionId=revision,
        blockId="sink",
        sourceObjectId=source,
    )
    admission = "sink-admission"
    manager = GolRuntimeManager(_SinkPermitGateway())
    state = PostgresRuntimeState(
        stores=PostgresStores(
            client, VectorStore(client, config), GraphStore(client, config)
        )
    )

    async def deliver(entity_id: str, identity_id: int, reader: str) -> None:
        command_id = uuid4()
        token = uuid4()
        key = f"vision/1/{pipeline}/{command_id}/sink"
        async with client.tenant_connection(tenant_id) as conn:
            await conn.execute(
                """
                INSERT INTO pipeline_executions (
                    idempotency_key, tenant_id, pipeline, command_id, correlation_id,
                    step, status, attempt, publication_revision, lease_expires_at,
                    lease_token, sink_admission_sha256
                ) VALUES (%s, %s, %s, %s, %s, 'sink', 'running', 0, %s,
                          clock_timestamp() + INTERVAL '1 minute', %s, %s)
                """,
                (
                    key,
                    tenant_id,
                    pipeline,
                    str(command_id),
                    str(command_id),
                    revision,
                    token,
                    sha256(admission.encode()).digest(),
                ),
            )
        fence = ExecutionFence.for_command(
            tenant_id=tenant_id,
            pipeline_identity=pipeline,
            publication_revision=revision,
            step="sink",
            command_id=command_id,
            attempt=0,
            lease_token=token,
            admission=admission,
        )
        async with manager.bind(request, admission=admission):
            assert await sink_to_db_batch(
                state=state,
                postgres_config=config,
                resolved_items=[
                    [
                        {
                            "resolved_entity_id": entity_id,
                            "gol_value": {"name": entity_id},
                            "licorne_identity_id": identity_id,
                            "embedding": [1.0]
                            + [0.0] * (config.vector_dimensions - 1),
                        }
                    ]
                ],
                record_ids=[record_id],
                sources=["fixture"],
                tenant_ids=[tenant_id],
                event_types=["Observation"],
                raw_payloads=[
                    {
                        "authz": {
                            "requested_resource": source,
                            "tuples": [
                                {
                                    "resource": source,
                                    "relation": "reader",
                                    "subject": reader,
                                }
                            ],
                        }
                    }
                ],
                event_times=["2026-10-05T00:00:00Z"],
                entity_type="Entity",
                modality="text",
                edge_type="APPEARS_IN",
                state_type="observation",
                gol_symbol_key="operations::Person",
                gol_event_symbol_key="operations::Observation",
                gol_edge_symbol_key="operations::Observed",
                gol_entity_state_symbol_key="operations::State",
                gol_embedding_symbol_key="operations::Embedding",
                event_values=[{"source_id": record_id}],
                execution_fence=fence,
            ) == [True]

    await deliver("fanout-entity-a", 41, "user:former-reader")
    unrelated = [
        {
            "tenant_id": tenant_id,
            "resource": "entity_state:tenant-a/unrelated",
            "relation": relation,
            "subject": subject,
        }
        for relation, subject in (
            ("parent", "tenant:tenant-a"),
            ("source", "raw:tenant-a/unrelated-source"),
        )
    ]
    async with client.tenant_connection(tenant_id) as conn:
        claimed = await conn.execute(
            """
            UPDATE authz_outbox
            SET next_retry_at = clock_timestamp() + INTERVAL '30 seconds',
                tuples_json = tuples_json || %s::jsonb
            WHERE object_id = %s
            RETURNING id, xmin::text, next_retry_at
            """,
            (json.dumps(unrelated), record_id),
        )
        row_id, previous_version, previous_expiry = TypeAdapter(
            tuple[int, str, datetime]
        ).validate_python(await claimed.fetchone(), strict=True)

    await deliver("fanout-entity-b", 42, "user:current-reader")

    async with manager.bind(request, admission=admission):
        event_id = scoped_instance_id(f"evt_{record_id}")
    async with client.tenant_connection(tenant_id) as conn:
        for table, field in (
            ("identity_links", "licorne_identity_id"),
            ("entity_states", "entity_id"),
            ("entity_embeddings", "entity_id"),
        ):
            check = await conn.execute(
                sql.SQL(
                    "SELECT {} FROM {} WHERE entity_id LIKE 'fanout-entity-%' ORDER BY entity_id"
                ).format(sql.Identifier(field), sql.Identifier(table))
            )
            expected = (
                [(41,), (42,)]
                if table == "identity_links"
                else [("fanout-entity-a",), ("fanout-entity-b",)]
            )
            assert await check.fetchall() == expected
        edges = await conn.execute(
            """
            SELECT ag_catalog.agtype_to_jsonb(entity_id)
            FROM cypher('eskg_contract', $$
                MATCH (e:Entity)-[:APPEARS_IN]->(v:Event {id: $event_id})
                WHERE e.tenant_id = $tenant_id AND v.tenant_id = $tenant_id
                RETURN e.id ORDER BY e.id
            $$, %s::agtype) AS (entity_id agtype)
            """,
            (json.dumps({"event_id": event_id, "tenant_id": tenant_id}),),
        )
        assert await edges.fetchall() == [
            ("fanout-entity-a",),
            ("fanout-entity-b",),
        ]
        stale = await conn.execute(
            """
            DELETE FROM authz_outbox
            WHERE id = %s AND xmin = %s::xid AND next_retry_at > clock_timestamp()
            """,
            (row_id, previous_version),
        )
        assert stale.rowcount == 0
        pending = await conn.execute(
            """
            SELECT relationship.resource, relationship.relation, relationship.subject
            FROM authz_outbox AS outbox, LATERAL
                 jsonb_to_recordset(outbox.tuples_json)
                     AS relationship(resource text, relation text, subject text)
            WHERE outbox.id = %s AND outbox.next_retry_at = %s
            ORDER BY relationship.resource, relationship.relation, relationship.subject
            """,
            (row_id, previous_expiry),
        )
        assert await pending.fetchall() == [
            (
                "entity_state:tenant-a/fanout-entity-a",
                "parent",
                "tenant:tenant-a",
            ),
            ("entity_state:tenant-a/fanout-entity-a", "source", source),
            (
                "entity_state:tenant-a/fanout-entity-b",
                "parent",
                "tenant:tenant-a",
            ),
            ("entity_state:tenant-a/fanout-entity-b", "source", source),
            (f"event:tenant-a/{event_id}", "parent", "tenant:tenant-a"),
            (f"event:tenant-a/{event_id}", "source", source),
            (source, "reader", "user:current-reader"),
        ]

    async with client.tenant_connection("tenant-b") as conn:
        inaccessible = await conn.execute(
            "SELECT id FROM authz_outbox WHERE id = %s", (row_id,)
        )
        assert await inaccessible.fetchall() == []


async def _check_embedding_transaction(
    client: PostgresClient,
    config: PostgresConnectorConfig,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Trace transaction commands and visibility with the real tenant lease."""
    tenant_connection = client.tenant_connection
    async with tenant_connection("tenant-a") as connection:
        await connection.execute("""
            ALTER TABLE entity_embeddings
            ADD CONSTRAINT fixture_embedding_tx_check
            CHECK (entity_id <> 'fixture-embedding-reject')
        """)

    active = False

    def make_state_effect(**effect: object) -> GolEffect:
        return GolEffect.model_validate(
            {
                key: value
                for key, value in effect.items()
                if key not in {"tenant_id", "derived"}
            }
            | {"target": "operations::Embedding"}
        )

    @asynccontextmanager
    async def authorize(
        effects: Sequence[GolEffect], *, tenant_id: str
    ) -> AsyncGenerator[tuple[str, ...]]:
        nonlocal active
        assert tenant_id == "tenant-a"
        assert not active
        active = True
        try:
            yield ("fixture-receipt",) * len(effects)
        finally:
            active = False

    def embedding() -> EntityEmbedding:
        return EntityEmbedding(
            tenant_id="tenant-a",
            modality="text",
            vector=[1.0] + [0.0] * (config.vector_dimensions - 1),
        )

    async def stored_entities(tenant_id: str) -> list[tuple[object, ...]]:
        async with tenant_connection(tenant_id) as connection:
            cursor = await connection.execute("""
                SELECT entity_id
                FROM entity_embeddings
                WHERE entity_id LIKE 'fixture-embedding-%'
                ORDER BY entity_id
            """)
            return await cursor.fetchall()

    store = VectorStore(client, config)
    monkeypatch.setattr(
        "galadril_vision.connectors.postgres.vector.protected_gol_effects",
        authorize,
    )
    monkeypatch.setattr(
        "galadril_vision.connectors.postgres.vector.make_gol_state_effect",
        make_state_effect,
    )
    # Cold pgvector registration uses its own savepoints to fetch type metadata.
    # Prime both physical connections so the trace measures the batch writer.
    async with (
        tenant_connection("tenant-a") as first,
        tenant_connection("tenant-a") as second,
    ):
        for index, connection in enumerate((first, second)):
            await store.store_embeddings_batch_on_connection(
                connection,
                [(embedding(), f"vector-codec-warmup-{index}")],
                "tenant-a",
            )

    trace_supported = sys.platform == "linux"
    transaction_commands: list[list[bytes]] = []
    for rejected in (True, False):
        with (tmp_path / "vector-transaction.trace").open("w+b") as trace:

            @asynccontextmanager
            async def traced_lease(tenant_id: str):
                traced_connection = None
                try:
                    async with tenant_connection(tenant_id) as connection:
                        assert active
                        if trace_supported:
                            connection.pgconn.trace(trace.fileno())
                            traced_connection = connection
                        yield connection
                finally:
                    if traced_connection is not None:
                        traced_connection.pgconn.untrace()
                    assert active

            records = [
                (embedding(), "fixture-embedding-first"),
                (
                    embedding(),
                    "fixture-embedding-reject"
                    if rejected
                    else "fixture-embedding-second",
                ),
            ]
            with monkeypatch.context() as scoped:
                scoped.setattr(client, "tenant_connection", traced_lease)
                if rejected:
                    with pytest.raises(
                        Exception, match="fixture_embedding_tx_check"
                    ):
                        await store.store_embeddings_batch(records)
                else:
                    await store.store_embeddings_batch(records)

            trace.seek(0)
            protocol = trace.read()
        assert not active
        if trace_supported:
            transaction_commands.append(
                re.findall(
                    rb'\bQuery[\t ]+"?(SAVEPOINT|RELEASE|ROLLBACK TO|ROLLBACK|COMMIT)\b',
                    protocol,
                )
            )
            assert b"INSERT 0 1" in protocol
        if rejected:
            assert await stored_entities("tenant-a") == []

    assert await stored_entities("tenant-a") == [
        ("fixture-embedding-first",),
        ("fixture-embedding-second",),
    ]
    assert await stored_entities("tenant-b") == []
    if trace_supported:
        assert transaction_commands == [[b"ROLLBACK"], [b"COMMIT"]]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
