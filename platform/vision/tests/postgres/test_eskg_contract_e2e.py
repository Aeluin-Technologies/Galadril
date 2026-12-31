"""Validate ESKG provenance and tenant transactions on PostgreSQL with AGE."""

from __future__ import annotations

import asyncio
import base64
import json
import re
import struct
import sys
import zlib
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest
from galadril_ontology import (
    GolBlockContract,
    GolEffect,
    GolLease,
    GolRequest,
    GolRuntimeManager,
    GolSymbolKind,
    scoped_instance_id,
)
from galadril_pipeline.embedding_profiles import EmbeddingProfile
from galadril_vision.common.config import (
    IdentityResolutionConfig,
    PostgresConnectorConfig,
)
from galadril_vision.common.eskg import GolReference
from galadril_vision.common.exceptions import (
    GraphOperationError,
    VectorSearchError,
)
from galadril_vision.common.types import (
    EmbeddingProvenance,
    EntityEmbedding,
    EventRecord,
    EventType,
    GraphEdge,
    GraphVertex,
)
from galadril_vision.compute.tasks import (
    PostgresRuntimeState,
    PostgresStores,
    resolve_entities_batch,
    sink_to_db_batch,
)
from galadril_vision.connectors.postgres.client import PostgresClient
from galadril_vision.connectors.postgres.fence import ExecutionFence
from galadril_vision.connectors.postgres.graph import GraphStore
from galadril_vision.connectors.postgres.vector import IdentityWork, VectorStore
from galadril_vision.identity.licorne import LicorneActorRuntime
from profiled_branch import check_profiled_branch
from psycopg import sql
from pydantic import JsonValue, TypeAdapter
from testcontainers.community.postgres import PostgresContainer
from vision_sink_fixtures import SinkPermitGateway, claim_sink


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
            # Reproduce the two global graphs left by pre-profile deployments.
            await connection.execute("""
                CREATE INDEX idx_entity_embeddings ON entity_embeddings
                USING hnsw (embedding vector_cosine_ops)
            """)
            await connection.execute("""
                CREATE INDEX idx_identity_prototypes_vector ON identity_prototypes
                USING hnsw (embedding vector_cosine_ops)
            """)
        for _ in range(2):
            await client.close()
            await client.connect(initialize_database_infrastructure=True)
        async with client.tenant_connection("tenant-a") as connection:
            indexes = await connection.execute("""
                SELECT indexname FROM pg_indexes
                WHERE schemaname='public' AND indexname IN (
                    'idx_entity_embeddings', 'idx_identity_prototypes_vector',
                    'idx_entity_embeddings_profile'
                )
            """)
            assert await indexes.fetchall() == [
                ("idx_entity_embeddings_profile",)
            ]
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
        await _check_temporal_pivots(store)
        await _check_embedding_transaction(
            client, config, monkeypatch, tmp_path
        )
        monkeypatch.undo()
        await _check_sink_fanout(client, config)
        await check_profiled_branch(client, config)
        await _check_retail_identity_conflict(client, config)
    finally:
        await client.close()
        await asyncio.to_thread(container.stop)


async def _check_temporal_pivots(store: GraphStore) -> None:
    """Future and undated events cannot select a cohort or consume its budget."""
    tenant = "tenant-a"
    root = "cut-root"
    end = datetime(2026, 10, 5, 12, tzinfo=UTC)
    start = end - timedelta(hours=1)
    kinds = ("DERIVED_FROM", "OCCUR")
    # Entity business fields have no event clock contract.
    await store.ensure_vertex(
        GraphVertex(root, "Entity", tenant, {"timestamp": 42})
    )

    async def bridge(
        name: str,
        clock: str | None,
        *,
        reverse: bool = False,
        edge: dict[str, JsonValue] | None = None,
        observed_at: str | None = None,
    ) -> None:
        event_id, peer = f"cut-event-{name}", f"cut-peer-{name}"
        props: dict[str, JsonValue] = (
            {} if clock is None else {"timestamp": clock}
        )
        if observed_at is not None:
            props["observed_at"] = observed_at
        await store.ensure_vertex(GraphVertex(event_id, "Event", tenant, props))
        await store.ensure_vertex(GraphVertex(peer, "Entity", tenant))
        if reverse:
            first = GraphEdge(event_id, root, "OCCUR", tenant, edge or {})
            second = GraphEdge(peer, event_id, "DERIVED_FROM", tenant)
        else:
            first = GraphEdge(
                root, event_id, "DERIVED_FROM", tenant, edge or {}
            )
            second = GraphEdge(event_id, peer, "OCCUR", tenant)
        await store.create_edge(first)
        await store.create_edge(second)

    async def measured(limit: int) -> list[str]:
        return await store.get_event_ids_for_entities(
            [root], start, end, limit, kinds, tenant
        )

    await bridge("z", "2026-10-05T17:30:00+05:30", reverse=True)
    await bridge("y", "2026-10-05T11:00:00Z")
    expected = ["cut-event-y", "cut-event-z"]
    assert await measured(20) == expected
    assert await store.get_entity_k_hop_neighbors(
        root, 2, 2, 1, list(kinds), tenant, as_of=end
    ) == ["cut-peer-y"]

    # All additions precede the admissible IDs in the database sort order.
    await bridge("a", "2026-10-05T12:00:00.000001+00:00")
    await bridge("b", "2026-10-05T11:01:00-02:00", reverse=True)
    await bridge("c", None)
    await bridge("d", "2026-10-05T11:30:00")
    await bridge(
        "e",
        "2026-10-05T11:00:00Z",
        edge={"observed_at": "2026-10-05T12:00:01Z"},
    )
    await bridge("f", "2026-02-31T12:00:00Z")
    await bridge("j", start.isoformat(), observed_at="2026-10-05T12:00:01Z")
    await bridge(
        "g", start.isoformat(), reverse=True, edge={"timestamp": "invalid"}
    )
    await bridge(
        "h",
        start.isoformat(),
        reverse=True,
        edge={
            "timestamp": end.isoformat(),
            "observed_at": "2026-10-05T13:00:00Z",
        },
    )
    assert await measured(20) == expected
    assert await measured(1) == expected[:1]
    assert await store.get_entity_k_hop_neighbors(
        root, 2, 2, 1, list(kinds), tenant
    ) == ["cut-peer-a"]
    assert await store.get_entity_k_hop_neighbors(
        root, 2, 2, 1, list(kinds), tenant, as_of=end
    ) == ["cut-peer-y"]
    assert await store.get_entity_k_hop_neighbors(
        root, 2, 2, 20, list(kinds), tenant, as_of=end
    ) == ["cut-peer-y", "cut-peer-z"]
    assert not await store.get_entity_k_hop_neighbors(
        root, 1, 2, 20, list(kinds), "tenant-b", as_of=end
    )
    await bridge("i", (start - timedelta(days=1)).isoformat())
    assert await measured(20) == expected
    assert await store.get_entity_k_hop_neighbors(
        root, 1, 1, 3, list(kinds), tenant, as_of=end
    ) == ["cut-event-i", *expected]
    # Two distinct IDs can differ only by a pair of enclosing quotes.
    quoted = '"cut-event-z"'
    await store.ensure_vertex(
        GraphVertex(quoted, "Event", tenant, {"timestamp": end.isoformat()})
    )
    await store.create_edge(GraphEdge(root, quoted, "DERIVED_FROM", tenant))
    assert await measured(1) == [quoted]
    assert await measured(20) == [quoted, *expected]
    links = await store.get_relationship_observations(
        [root, quoted], kinds, tenant
    )
    assert [link[:3] for link in links] == [(root, quoted, "DERIVED_FROM")]
    await store.create_edge(GraphEdge(quoted, root, "OCCUR", tenant))
    assert await measured(2) == [quoted, expected[0]]
    # One inadmissible path must not veto an independent admissible path.
    await store.create_edge(GraphEdge("cut-event-e", root, "OCCUR", tenant))
    assert await measured(20) == [quoted, "cut-event-e", *expected]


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
    manager = GolRuntimeManager(SinkPermitGateway())
    state = PostgresRuntimeState(
        stores=PostgresStores(
            client, VectorStore(client, config), GraphStore(client, config)
        )
    )

    async def deliver(
        entity_id: str,
        identity_id: int,
        reader: str,
        provenance: EmbeddingProvenance | None = None,
        *,
        source_field: str | None = None,
    ) -> None:
        fence = await claim_sink(
            client,
            tenant_id=tenant_id,
            pipeline=pipeline,
            revision=revision,
            admission=admission,
            command_id=uuid4(),
        )
        async with manager.bind(request, admission=admission):
            assert await sink_to_db_batch(
                state=state,
                postgres_config=config,
                resolved_items=[
                    [
                        {
                            **(provenance.fields() if provenance else {}),
                            "resolved_entity_id": entity_id,
                            "gol_value": {"name": entity_id},
                            "source_field": source_field,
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

    # The same encoder can be the index role of several asymmetric spaces.
    for digest in ("a" * 64, "b" * 64, "a" * 64):
        await deliver(
            "fanout-entity-b",
            42,
            "user:current-reader",
            EmbeddingProvenance(
                embedding_profile=digest,
                embedding_execution_id="d" * 64,
                embedding_artifact_sha256="e" * 64,
                model_name="fixture/encoder",
                model_version="rev",
            ),
        )
    with pytest.raises(GraphOperationError, match="observation conflict"):
        await deliver(
            "fanout-entity-b",
            42,
            "user:current-reader",
            EmbeddingProvenance(
                embedding_profile="c" * 64,
                embedding_execution_id="d" * 64,
                embedding_artifact_sha256="e" * 64,
                model_name="fixture/encoder",
                model_version="rev",
            ),
            source_field="other-field",
        )
    async with client.tenant_connection(tenant_id) as conn:
        versions = await conn.execute("""
            SELECT embedding_profile, metadata->'gol_value'->>'model_name',
                   metadata->'gol_value'->>'embedding_execution_id'
            FROM entity_embeddings WHERE entity_id='fanout-entity-b'
            AND embedding_profile IS NOT NULL ORDER BY embedding_profile
        """)
        assert await versions.fetchall() == [
            ("a" * 64, "fixture/encoder", "d" * 64),
            ("b" * 64, "fixture/encoder", "d" * 64),
        ]


# Exact float32 outputs of E2ESigLIP2Model for retail.csv source rows 7281/7282.
# The pinned CPU INT8 export is 99f5d40afb5331b81eecee4bb02c360fbb9cdf8a.
_RETAIL_VECTORS = (
    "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"
    "dGrjoxthUBTYQWPuSvL+D/+CyII="
)
_RETAIL_VECTOR_SHA256 = (
    "83ced3cb93f4e97f4901da156f50afcb9e97389faad46aafb5aeb5a6f7888382"
)

_RETAIL_ITEMS = TypeAdapter(list[dict[str, JsonValue]])


class _RetailPermitGateway(SinkPermitGateway):
    """Admit only this test's exact identity reads, then the native sink plan."""

    @asynccontextmanager
    async def protected(
        self,
        request: GolRequest,
        selected: GolLease,
        admission: str,
        *,
        effects: Sequence[GolEffect],
    ) -> AsyncGenerator[tuple[str | None, ...]]:
        assert request.tenant_id == selected.tenant_id == "retail-age"
        assert admission == "sink-admission"
        if request.block_id == "sink":
            assert len(effects) == 5
        else:
            assert request.block_id == "resolve"
            assert all(
                effect.purpose == "identity_resolution" for effect in effects
            )
        yield tuple(f"retail-effect-{index}" for index in range(len(effects)))

    @asynccontextmanager
    async def authorized_reads(
        self,
        request: GolRequest,
        selected: GolLease,
        admission: str,
        *,
        effects: Sequence[GolEffect],
    ) -> AsyncGenerator[tuple[bool, ...]]:
        assert request.tenant_id == selected.tenant_id == "retail-age"
        assert request.block_id == "resolve" and admission == "sink-admission"
        assert len(effects) == 1
        (candidate,) = effects
        assert candidate.operation == "read"
        assert candidate.target == "operations::State"
        assert candidate.receipt and candidate.instance_id
        yield (True,)


async def _reserve_retail_claim(
    client: PostgresClient,
    request: GolRequest,
    admission: str,
    payload: dict[str, JsonValue],
) -> ExecutionFence:
    command_id, token = uuid4(), uuid4()
    tenant = request.tenant_id
    pipeline = f"{tenant}/{request.pipeline_id}/{request.pipeline_revision_id}"
    step = request.block_id
    async with client.tenant_connection(tenant) as connection:
        await connection.execute(
            """
            INSERT INTO pipeline_executions (
                idempotency_key, tenant_id, pipeline, command_id, correlation_id,
                step, status, attempt, publication_revision, lease_expires_at,
                lease_token, sink_admission_sha256, sink_payload_sha256
            ) VALUES (%s, %s, %s, %s, %s, %s, 'running', 0, %s,
                      clock_timestamp() + INTERVAL '1 minute', %s, %s, %s)
            """,
            (
                f"vision/1/{pipeline}/{command_id}/{step}",
                tenant,
                pipeline,
                str(command_id),
                str(command_id),
                step,
                request.pipeline_revision_id,
                token,
                sha256(admission.encode()).digest(),
                sha256(
                    json.dumps(
                        payload, sort_keys=True, separators=(",", ":")
                    ).encode()
                ).digest(),
            ),
        )
    return ExecutionFence.for_command(
        tenant_id=tenant,
        pipeline_identity=pipeline,
        publication_revision=request.pipeline_revision_id,
        step=step,
        command_id=command_id,
        attempt=0,
        lease_token=token,
        admission=admission,
    )


async def _retail_sink_effect_counts(
    client: PostgresClient,
) -> tuple[object, ...]:
    async with client.tenant_connection("retail-age") as connection:
        cursor = await connection.execute(
            """
            SELECT
              (SELECT COUNT(*) FROM eskg_events WHERE tenant_id = 'retail-age'),
              (SELECT COUNT(*) FROM entity_states WHERE tenant_id = 'retail-age'),
              (SELECT COUNT(*) FROM entity_embeddings WHERE tenant_id = 'retail-age'),
              (SELECT COUNT(*) FROM authz_outbox WHERE tenant_id = 'retail-age'),
              (SELECT COUNT(*) FROM pipeline_executions
               WHERE tenant_id = 'retail-age' AND step = 'sink' AND sink_effect_committed),
              (SELECT COUNT(*) FROM cypher('eskg_contract', $$
                 MATCH (:Entity {tenant_id: 'retail-age'})-[e:APPEARS_IN]->
                       (:Event {tenant_id: 'retail-age'}) RETURN e
               $$) AS (e agtype)),
              (SELECT COUNT(*) FROM cypher('eskg_contract', $$
                 MATCH (v {tenant_id: 'retail-age'}) RETURN v
               $$) AS (v agtype))
            """
        )
        counts: tuple[object, ...] | None = await cursor.fetchone()
        assert counts is not None
        return counts


async def _check_retail_identity_conflict(
    client: PostgresClient, config: PostgresConnectorConfig
) -> None:
    """Resolve real retail evidence and roll back a conflicting fenced vertex."""
    payload = zlib.decompress(base64.b64decode(_RETAIL_VECTORS, validate=True))
    assert sha256(payload).hexdigest() == _RETAIL_VECTOR_SHA256
    floats = struct.unpack("<1536f", payload)
    observations = (
        ("7281", "84375", floats[:768]),
        ("7282", "21217", floats[768:]),
    )
    tenant = "retail-age"
    admission = "sink-admission"
    manager = GolRuntimeManager(_RetailPermitGateway())
    vector = VectorStore(client, config)
    state = PostgresRuntimeState(
        stores=PostgresStores(client, vector, GraphStore(client, config))
    )
    resolver = LicorneActorRuntime(
        IdentityResolutionConfig(
            enabled=True,
            pipeline_probability_weight=0.0,
            candidate_log_prior=3.0,
            noise_log_prior=-10.0,
        )
    )
    contract = GolBlockContract(state_symbol_key="operations::State")
    decisions: list[dict[str, JsonValue]] = []
    try:
        for record_id, stock, embedding in observations:
            source = f"raw:{tenant}/retail/{record_id}"
            request = GolRequest(
                tenantId=tenant,
                pipelineId="pipeline",
                pipelineRevisionId="e" * 32,
                blockId="resolve",
                sourceObjectId=source,
            )
            record: dict[str, JsonValue] = {
                "record_id": record_id,
                "tenant_id": tenant,
                "source": "e2e_text",
                "timestamp": "2010-12-03T16:35:00+00:00",
            }
            prediction: dict[str, JsonValue] = {
                "embedding": list(embedding),
                "type": "text",
                "label": f"retail-stock-{stock}",
                "gol_value": {"display_name": f"retail-stock-{stock}"},
            }
            inference: dict[str, JsonValue] = {
                "prediction": prediction,
                "confidence": 1.0,
                "model_name": "e2e_siglip2",
                "model_version": "2.1.0",
                "raw_modality": "text",
            }
            fence = await _reserve_retail_claim(
                client,
                request,
                admission,
                {"record": record, "data": inference},
            )

            async def resolve(
                work: IdentityWork,
                inference: dict[str, JsonValue] = inference,
                record: dict[str, JsonValue] = record,
            ) -> dict[str, JsonValue]:
                (items,) = await resolve_entities_batch(
                    state=state,
                    postgres_config=config,
                    inference_results=[inference],
                    tenant_ids=[tenant],
                    modality="e2e",
                    threshold=0.85,
                    resolver=resolver,
                    records=[record],
                    identity_work=work,
                )
                data: list[JsonValue] = [
                    *_RETAIL_ITEMS.validate_json(json.dumps(items), strict=True)
                ]
                return {"record": record, "data": data}

            async with manager.bind(request, contract, admission=admission):
                output = await vector.run_identity_work(fence, resolve)
                (resolved,) = _RETAIL_ITEMS.validate_python(
                    output["data"], strict=True
                )
            decisions.append(resolved)
            if len(decisions) == 1:
                assert resolved["resolution_action"] == "create"
            else:
                first, second = decisions
                assert second["resolution_action"] == "assign_known"
                assert (
                    second["resolved_entity_id"] == first["resolved_entity_id"]
                )
                assert (
                    second["licorne_identity_id"]
                    == first["licorne_identity_id"]
                )
                assert second["gol_value"] != first["gol_value"]

            sink = request.model_copy(update={"block_id": "sink"})
            fence = await _reserve_retail_claim(client, sink, admission, output)
            async with manager.bind(sink, admission=admission):
                write = sink_to_db_batch(
                    state=state,
                    postgres_config=config,
                    resolved_items=[[dict(resolved)]],
                    record_ids=[record_id],
                    sources=["e2e_text"],
                    tenant_ids=[tenant],
                    event_types=["Observation"],
                    raw_payloads=[
                        {
                            "authz": {
                                "requested_resource": source,
                                "tuples": [
                                    {
                                        "resource": source,
                                        "relation": "reader",
                                        "subject": "user:retail-reader",
                                    }
                                ],
                            },
                        }
                    ],
                    event_times=["2010-12-03T16:35:00+00:00"],
                    entity_type="Entity",
                    modality="text",
                    edge_type="APPEARS_IN",
                    state_type="observation",
                    gol_symbol_key="operations::Person",
                    gol_event_symbol_key="operations::Observation",
                    gol_edge_symbol_key="operations::Observed",
                    gol_entity_state_symbol_key="operations::State",
                    gol_embedding_symbol_key="operations::Embedding",
                    event_values=[{"kind": "Observation"}],
                    execution_fence=fence,
                )
                if len(decisions) == 1:
                    assert await write == [True]
                else:
                    with pytest.raises(
                        GraphOperationError,
                        match="vertex kind or ontology revision conflict",
                    ):
                        await write
            assert await _retail_sink_effect_counts(client) == (
                1,
                1,
                1,
                1,
                1,
                1,
                2,
            )
    finally:
        await resolver.close()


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
    profile = EmbeddingProfile.model_validate_json(
        Path(
            "platform/pipeline/tests/fixtures/embedding_profile.json"
        ).read_bytes()
    )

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
                SELECT entity_id, embedding_profile,
                       metadata->'gol_value'->>'embedding_profile',
                       metadata->'gol_value'->>'embedding_execution_id',
                       metadata->'gol_value'->>'embedding_artifact_sha256'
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

            profiled = embedding()
            profiled.provenance = EmbeddingProvenance(
                embedding_profile=profile.space_id,
                embedding_execution_id=profile.index.execution_id,
                embedding_artifact_sha256=profile.index.artifact_sha256,
                model_name=profile.index.model,
                model_version=profile.index.revision,
            )
            with pytest.raises(VectorSearchError, match="observation"):
                await store.store_embeddings_batch(
                    [(profiled, "fixture-embedding-first")]
                )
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
        ("fixture-embedding-first", None, None, None, None),
        ("fixture-embedding-second", None, None, None, None),
    ]
    assert await stored_entities("tenant-b") == []
    if trace_supported:
        assert transaction_commands == [[b"ROLLBACK"], [b"COMMIT"]]

    @asynccontextmanager
    async def allow_read(**_scope: object) -> AsyncGenerator[None]:
        yield

    other_space = EmbeddingProfile.create(
        query=profile.query, index=profile.index, dimension=1024, metric="l2"
    )
    with monkeypatch.context() as scoped:
        scoped.setattr(
            "galadril_vision.connectors.postgres.vector.protected_gol_state_effect",
            allow_read,
        )
        for tenant, space, found in (
            ("tenant-a", profile, False),
            ("tenant-b", profile, False),
            ("tenant-a", other_space, False),
        ):
            assert (
                await store.has_embeddings(
                    tenant_id=tenant, profile=space, modality=None
                )
                is found
            )
            matches = await store.find_similar(
                embedding().vector,
                "text",
                tenant,
                profile=space,
                query_encoder=space.query,
            )
            assert matches == []


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
