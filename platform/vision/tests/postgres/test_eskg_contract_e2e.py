"""Validate ESKG provenance and tenant transactions on PostgreSQL with AGE."""

from __future__ import annotations

import asyncio
import re
import sys
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from galadril_ontology import GolEffect, GolSymbolKind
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
from galadril_vision.connectors.postgres.client import PostgresClient
from galadril_vision.connectors.postgres.graph import GraphStore
from galadril_vision.connectors.postgres.vector import VectorStore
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
    finally:
        await client.close()
        await asyncio.to_thread(container.stop)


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
