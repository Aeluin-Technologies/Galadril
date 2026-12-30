"""Unit tests targeting the Apache AGE and TimescaleDB data access layer."""

from __future__ import annotations

import pickle
from collections.abc import AsyncGenerator, Iterator, Sequence
from contextlib import asynccontextmanager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from galadril_ontology import GolDenied, GolEffect, protected_gol_state_effect
from galadril_vision.common.config import PostgresConnectorConfig
from galadril_vision.common.exceptions import GraphOperationError
from galadril_vision.common.types import (
    EntityStateRecord,
    EventRecord,
    EventType,
    GraphEdge,
    GraphVertex,
)
from galadril_vision.connectors.postgres.client import PostgresClient
from galadril_vision.connectors.postgres.graph import GraphStore
from psycopg import AsyncConnection, sql
from psycopg.rows import TupleRow
from pydantic import ConfigDict, JsonValue, TypeAdapter


@pytest.mark.anyio
async def test_business_labels_are_rejected_before_age_mutation(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    store = GraphStore(mock_postgres_client.client, postgres_config)
    conn = _ConnectionMock()
    with pytest.raises(GraphOperationError, match="structural kind"):
        await store.ensure_vertex_on_connection(
            conn.connection, GraphVertex("person-1", "Person", "tenant-a")
        )
    conn.execute.assert_not_awaited()


@pytest.mark.anyio
async def test_vertex_identity_is_serialized_across_structural_labels(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    store = GraphStore(mock_postgres_client.client, postgres_config)
    conn = _ConnectionMock()
    await store.ensure_vertex_on_connection(
        conn.connection, GraphVertex("opaque", "Entity", "tenant-a")
    )
    assert conn.execute.await_count == 3
    statement, parameters = _executed_args(conn.execute, 0)
    assert "pg_advisory_xact_lock" in _sql_text(statement)
    assert parameters == (
        "vision_graph",
        "tenant-a",
        "opaque",
    )
    lookup, parameters = _executed_args(conn.execute, 1)
    assert "LIMIT 2" in _sql_text(lookup)
    assert _cypher_parameters(parameters) == {
        "tenant_id": "tenant-a",
        "id": "opaque",
    }


@pytest.mark.anyio
@pytest.mark.parametrize(
    "existing",
    [
        [("Entity", None, None), ("Entity", None, None)],
        [("Entity", None)],
        [("Event", None, None)],
    ],
)
async def test_conflicting_vertex_catalogue_prevents_mutation(
    existing: list[tuple[object, ...]],
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    store = GraphStore(mock_postgres_client.client, postgres_config)
    conn = _ConnectionMock(rows=existing)

    with pytest.raises(GraphOperationError, match="conflict"):
        await store.ensure_vertex_on_connection(
            conn.connection, GraphVertex("opaque", "Entity", "tenant-a")
        )

    assert conn.execute.await_count == 2


@pytest.mark.anyio
async def test_vertex_without_receipt_never_reaches_age(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    @asynccontextmanager
    async def missing_receipt(**kwargs: object) -> AsyncGenerator[None]:
        yield None

    store = GraphStore(mock_postgres_client.client, postgres_config)
    conn = _ConnectionMock()
    with (
        patch(
            "galadril_vision.connectors.postgres.graph.protected_gol_state_effect",
            new=missing_receipt,
        ),
        pytest.raises(GraphOperationError, match="receipt unavailable"),
    ):
        await store.ensure_vertex_on_connection(
            conn.connection, GraphVertex("opaque", "Entity", "tenant-a")
        )

    conn.execute.assert_not_awaited()


@pytest.mark.anyio
async def test_vertex_mutation_requires_age_to_return_a_record(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    store = GraphStore(mock_postgres_client.client, postgres_config)
    conn = _ConnectionMock(row=None)

    with pytest.raises(GraphOperationError, match="conflict"):
        await store.ensure_vertex_on_connection(
            conn.connection, GraphVertex("opaque", "Entity", "tenant-a")
        )

    assert conn.execute.await_count == 3


@pytest.mark.anyio
async def test_event_classification_does_not_become_age_label(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    store = GraphStore(mock_postgres_client.client, postgres_config)
    conn = _ConnectionMock()
    await store.insert_event_on_connection(
        conn.connection,
        EventRecord(
            event_id="opaque-event",
            tenant_id="tenant-a",
            event_type=EventType.TRANSACTION,
        ),
    )
    statement, parameters = _executed_args(conn.execute, 2)
    query = _sql_text(statement)
    params = _cypher_parameters(parameters)
    assert "v:Event" in query
    assert "v:Transaction" not in query
    assert "Transaction" in params.values()


@pytest.mark.anyio
async def test_edges_require_structural_endpoint_pairs(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    store = GraphStore(mock_postgres_client.client, postgres_config)
    conn = _ConnectionMock(row=None)
    with pytest.raises(GraphOperationError, match="endpoints"):
        await store.create_edge_on_connection(
            conn.connection,
            GraphEdge("entity", "event", "TRIGGERS", "tenant-a"),
        )
    query = _sql_text(_executed_args(conn.execute)[0])
    assert "label(a)" in query and "label(b)" in query
    assert "State" in query and "Event" in query


@pytest.mark.anyio
async def test_unknown_relation_is_rejected_before_age_mutation(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    store = GraphStore(mock_postgres_client.client, postgres_config)
    conn = _ConnectionMock()
    with pytest.raises(GraphOperationError, match="relation"):
        await store.create_edge_on_connection(
            conn.connection,
            GraphEdge("a", "b", "CUSTOM_BUSINESS_LINK", "tenant-a"),
        )
    conn.execute.assert_not_awaited()


DummyGraphVertex = GraphVertex
DummyGraphEdge = GraphEdge
DummyEventRecord = EventRecord
DummyEntityStateRecord = EntityStateRecord
DummyEventType = EventType


class _PostgresClientMock:
    """Expose lease factories for assertions without reading dynamic attributes."""

    def __init__(self) -> None:
        self.tenant_connection = MagicMock()
        self.maintenance_connection = MagicMock()
        self.client: PostgresClient = MagicMock(
            spec=PostgresClient,
            tenant_connection=self.tenant_connection,
            maintenance_connection=self.maintenance_connection,
        )


@dataclass(slots=True)
class _QueryResult:
    fetchone: AsyncMock
    fetchall: AsyncMock


class _ConnectionMock:
    """Expose query mocks independently of the connection passed to GraphStore."""

    def __init__(
        self,
        *,
        row: tuple[object, ...] | None = ("graph-record",),
        rows: Sequence[tuple[object, ...]] = (),
    ) -> None:
        self.result = _QueryResult(
            fetchone=AsyncMock(return_value=row),
            fetchall=AsyncMock(return_value=list(rows)),
        )
        self.execute = AsyncMock(return_value=self.result)
        self.cursor = MagicMock()
        self.transaction = MagicMock()
        self.connection: AsyncConnection[TupleRow] = MagicMock(
            spec=AsyncConnection,
            execute=self.execute,
            cursor=self.cursor,
            transaction=self.transaction,
        )


def _executed_args(execute: AsyncMock, index: int = -1) -> tuple[object, ...]:
    """Read the recorded arguments without trusting the mock's dynamic fields."""
    arguments: tuple[object, ...] = execute.await_args_list[index].args
    return arguments


def _sql_text(statement: object) -> str:
    if isinstance(statement, str):
        return statement
    assert isinstance(statement, sql.Composable)
    return statement.as_string(None)


def _cypher_parameters(parameters: object) -> dict[str, JsonValue]:
    match parameters:
        case (str() as payload,) | (str() as payload, int()):
            return TypeAdapter(dict[str, JsonValue]).validate_json(payload)
        case _:
            pytest.fail("Expected an encoded Cypher parameter map")


@pytest.fixture
def mock_postgres_client() -> _PostgresClientMock:
    """Supply the graph's application and maintenance lease factories."""
    return _PostgresClientMock()


@pytest.fixture
def postgres_config() -> PostgresConnectorConfig:
    """Use the production configuration contract for graph tests."""
    return PostgresConnectorConfig(
        database="vision",
        host="localhost",
        user="vision",
        password="test",
        graph_name="vision_graph",
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "invalid_key", ["invalid-label-hyphen", "injection; DROP TABLE;"]
)
async def test_vertex_write_rejects_invalid_cypher_properties(
    invalid_key: str,
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Reject dynamic property names before executing an AGE mutation."""
    store = GraphStore(mock_postgres_client.client, postgres_config)
    conn = _ConnectionMock()

    with pytest.raises(GraphOperationError, match="invalid Cypher identifier"):
        await store.ensure_vertex_on_connection(
            conn.connection,
            GraphVertex("record", "Entity", "tenant-a", {invalid_key: 1}),
        )

    assert conn.execute.await_count == 2


def test_graph_operation_error_survives_worker_serialization() -> None:
    """Preserves the actual AGE failure when Ray transports worker errors."""
    error = GraphOperationError(
        "get_entity_k_hop_neighbor", "AGE rejected query"
    )

    restored = TypeAdapter(
        GraphOperationError, config=ConfigDict(arbitrary_types_allowed=True)
    ).validate_python(pickle.loads(pickle.dumps(error)))
    assert restored.operation == error.operation
    assert restored.reason == error.reason


@pytest.mark.anyio
async def test_vertex_write_binds_sorted_cypher_properties(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Pass business properties through parameters and keep mandatory metadata."""
    store = GraphStore(mock_postgres_client.client, postgres_config)
    conn = _ConnectionMock()

    await store.ensure_vertex_on_connection(
        conn.connection,
        GraphVertex(
            "record", "Entity", "tenant-a", {"b_prop": 2, "a_prop": "test"}
        ),
    )

    statement, parameters = _executed_args(conn.execute)
    query = _sql_text(statement)
    assert "v.a_prop = $p_0" in query
    assert "v.b_prop = $p_1" in query
    props = _cypher_parameters(parameters)
    assert props["p_0"] == "test"
    assert props["p_1"] == 2

    await store.ensure_vertex_on_connection(
        conn.connection,
        GraphVertex("record", "Entity", "tenant-a"),
    )

    statement, parameters = _executed_args(conn.execute)
    assert "v.a_prop" not in _sql_text(statement)
    assert "v.b_prop" not in _sql_text(statement)
    assert _cypher_parameters(parameters)["tenant_id"] == "tenant-a"


def test_state_write_preserves_numeric_evidence() -> None:
    """Sign the projected fields and preserve the caller-owned input."""
    value: dict[str, JsonValue] = {
        "scalar_evidence": {"first": 2, "second": 1.5},
        "resolution_probabilities": [["entity-b", 0.8]],
        "label": "Known state",
    }
    state = EntityStateRecord(
        "entity-a", "event-a", "Location", value, datetime.now(UTC), "tenant-a"
    )

    with patch(
        "galadril_vision.common.eskg.scoped_instance_id", return_value="state-a"
    ):
        effect = GraphStore.state_write_effect(state, "tests.scope::Value")

    assert effect.instance_id == "state-a"
    assert effect.proposal == {
        "scalar_names": ["first", "second"],
        "scalar_values": [2, 1.5],
        "resolution_labels": ["entity-b"],
        "resolution_scores": [0.8],
        "display_label": "Known state",
        "entity_id": state.entity_id,
        "event_id": state.event_id,
        "event_time": state.event_time.isoformat(),
        "state_type": state.state_type,
        "tenant_id": state.tenant_id,
    }
    assert set(value) == {
        "scalar_evidence",
        "resolution_probabilities",
        "label",
    }


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"scalar_names": []}, "Conflicting state projection fields"),
        ({"tenant_id": "other-tenant"}, "Conflicting state provenance"),
        (
            {"scalar_evidence": {"reading": "invalid"}},
            "Invalid numeric evidence",
        ),
    ],
)
def test_state_write_rejects_untrustworthy_evidence(
    payload: dict[str, JsonValue], message: str
) -> None:
    """Reject ambiguous or malformed evidence before building a permit request."""
    state = EntityStateRecord(
        "entity-a",
        "event-a",
        "Location",
        payload,
        datetime.now(UTC),
        "tenant-a",
    )

    with pytest.raises(GraphOperationError, match=message):
        GraphStore.state_write_effect(state, "tests.scope::Value")


@pytest.mark.anyio
async def test_relationship_observations_decode_age_rows(
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Keep structural observations across AGE's JSON representations."""
    rows: list[tuple[object, ...]] = [
        ("a", "b", "DERIVED_FROM", {"confidence": 0.8}),
        ("a", '"b"', "DERIVED_FROM", {}),
        ("b", "c", "DERIVED_FROM", '{"confidence":0.5}'),
        ("c", "d", "DERIVED_FROM", "invalid"),
        ("d", "e", "DERIVED_FROM", "[]"),
        ("e", "f", "DERIVED_FROM", None),
        ("ignored",),
    ]
    cursor = AsyncMock(fetchall=AsyncMock(return_value=rows))
    conn = MagicMock(cursor=MagicMock(return_value=nullcontext(cursor)))
    tenant_connection = MagicMock(return_value=nullcontext(conn))
    store = GraphStore(
        MagicMock(tenant_connection=tenant_connection), postgres_config
    )

    assert await store.get_relationship_observations([], (), "tenant-a") == ()
    tenant_connection.assert_not_called()

    observations = await store.get_relationship_observations(
        ["a", "b", "c", "d", "e", "f"], ("DERIVED_FROM",), "tenant-a"
    )

    tenant_connection.assert_called_once_with("tenant-a")
    assert observations == (
        ("a", "b", "DERIVED_FROM", {"confidence": 0.8}),
        ("a", '"b"', "DERIVED_FROM", {}),
        ("b", "c", "DERIVED_FROM", {"confidence": 0.5}),
        ("c", "d", "DERIVED_FROM", {}),
        ("d", "e", "DERIVED_FROM", {}),
        ("e", "f", "DERIVED_FROM", {}),
    )


@pytest.mark.anyio
async def test_graph_store_initialization(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Validates schema execution during setup."""
    mock_conn = _ConnectionMock()
    mock_postgres_client.maintenance_connection.return_value = nullcontext(
        mock_conn.connection
    )

    store = GraphStore(mock_postgres_client.client, postgres_config)
    await store.initialize()

    mock_conn.execute.assert_called_once()


@pytest.mark.anyio
@patch(
    "galadril_vision.connectors.postgres.graph.normalize_tenant_id",
    return_value="tenant-abc",
)
@patch("galadril_vision.connectors.postgres.graph.require_same_tenant")
async def test_ensure_vertex_processing(
    mock_require_tenant: MagicMock,
    mock_norm_tenant: MagicMock,
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Ensures vertex parameter extraction, tenant safety verification, and execution match requirements."""
    mock_conn = _ConnectionMock()
    mock_conn.transaction.return_value = nullcontext()
    mock_postgres_client.tenant_connection.return_value = nullcontext(
        mock_conn.connection
    )

    store = GraphStore(mock_postgres_client.client, postgres_config)
    vertex = DummyGraphVertex(
        vertex_id="v-1",
        label="Entity",
        tenant_id="tenant-abc",
        properties={"tenant_id": "tenant-abc", "speed": 45},
    )

    await store.ensure_vertex(vertex)
    assert mock_conn.execute.await_count == 3


@pytest.mark.anyio
async def test_ensure_vertex_failure_wrapping(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Guarantees exceptions are cleanly intercepted and wrapped into GraphOperationError containers."""
    mock_conn = _ConnectionMock()
    mock_conn.transaction.side_effect = RuntimeError("Database offline")
    mock_postgres_client.tenant_connection.return_value = nullcontext(
        mock_conn.connection
    )

    store = GraphStore(mock_postgres_client.client, postgres_config)
    vertex = DummyGraphVertex(
        vertex_id="v-1", label="Entity", tenant_id="t", properties={}
    )

    with pytest.raises(GraphOperationError, match="ensure_vertex"):
        await store.ensure_vertex(vertex)


@pytest.mark.anyio
@patch(
    "galadril_vision.connectors.postgres.graph.normalize_tenant_id",
    return_value="tenant-abc",
)
async def test_create_edge_processing(
    mock_norm_tenant: MagicMock,
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Ensures edge parameter parsing transformations correctly strip constraints before execution."""
    mock_conn = _ConnectionMock()
    mock_conn.transaction.return_value = nullcontext()
    mock_postgres_client.tenant_connection.return_value = nullcontext(
        mock_conn.connection
    )

    store = GraphStore(mock_postgres_client.client, postgres_config)
    edge = DummyGraphEdge(
        source_vertex_id="v-1",
        target_vertex_id="v-2",
        edge_type="DERIVED_FROM",
        tenant_id="tenant-abc",
        properties={"weight": 1.5},
    )

    await store.create_edge(edge)
    mock_conn.execute.assert_called_once()


@pytest.mark.anyio
async def test_create_edge_failure_wrapping(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Validates error catching abstractions inside standard edge storage routines."""
    mock_conn = _ConnectionMock()
    mock_conn.transaction.side_effect = RuntimeError("Transaction aborted")
    mock_postgres_client.tenant_connection.return_value = nullcontext(
        mock_conn.connection
    )

    store = GraphStore(mock_postgres_client.client, postgres_config)
    edge = DummyGraphEdge(
        source_vertex_id="a",
        target_vertex_id="b",
        edge_type="E",
        tenant_id="t",
        properties={},
    )

    with pytest.raises(GraphOperationError, match="create_edge"):
        await store.create_edge(edge)


@pytest.mark.anyio
async def test_upsert_causal_link_versions_causes_relationship(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Persists each observation-window inference as a distinct CAUSES edge."""
    mock_conn = _ConnectionMock()
    mock_conn.transaction.return_value = nullcontext()
    mock_postgres_client.tenant_connection.return_value = nullcontext(
        mock_conn.connection
    )
    store = GraphStore(mock_postgres_client.client, postgres_config)

    with patch(
        "galadril_vision.connectors.postgres.graph.scoped_instance_id",
        return_value="causal-link",
        create=True,
    ):
        await store.upsert_causal_link(
            source_feature="FacialExpressionShift.confidence",
            target_feature="TextSentimentChange.sentiment",
            properties={
                "inference_id": "run-1",
                "confidence_score": 0.87,
                "time_lag_seconds": 3.0,
            },
            tenant_id="tenant-abc",
        )

    assert mock_conn.execute.await_count == 2
    edge_query = _sql_text(_executed_args(mock_conn.execute, 1)[0])
    assert "MERGE (a:CausalVariable" in edge_query
    assert "CAUSES" in edge_query
    assert "inference_id: $inference_id" in edge_query


@pytest.mark.anyio
async def test_system_metric_helpers_routing(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Tests system metric injection layers and multi-edge influence generation cascades."""
    store = GraphStore(mock_postgres_client.client, postgres_config)

    with (
        patch.object(
            store, "ensure_vertex", new_callable=AsyncMock
        ) as mock_vertex,
        patch.object(store, "create_edge", new_callable=AsyncMock) as mock_edge,
    ):
        await store.upsert_metric_influence(
            "metric_a", "metric_b", {"factor": 0.8}, "tenant-1"
        )

        assert mock_vertex.call_count == 2
        mock_edge.assert_called_once()


@pytest.mark.anyio
async def test_get_entity_k_hop_neighbors_routing(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Verifies recursive hop queries filter structures and accurately evaluate depth limits."""
    execute = AsyncMock()
    fetchall = AsyncMock(
        side_effect=[
            [("neighbor-1",), ("neighbor-2",)],
            [("neighbor-3",)],
            [],
        ]
    )
    mock_cursor = MagicMock(execute=execute, fetchall=fetchall)

    mock_conn = _ConnectionMock()
    mock_conn.cursor.return_value = nullcontext(mock_cursor)
    mock_postgres_client.tenant_connection.return_value = nullcontext(
        mock_conn.connection
    )

    store = GraphStore(mock_postgres_client.client, postgres_config)

    empty_res = await store.get_entity_k_hop_neighbors(
        "ent-1", 1, 3, 10, [], "tenant-1"
    )
    assert empty_res == []

    res = await store.get_entity_k_hop_neighbors(
        "ent-1", 1, 3, 10, ["DERIVED_FROM", "LEADS_TO"], "tenant-1"
    )
    assert res == ["neighbor-1", "neighbor-2", "neighbor-3"]
    assert execute.await_count == 3
    first_params = _cypher_parameters(_executed_args(execute, 0)[1])
    second_params = _cypher_parameters(_executed_args(execute, 1)[1])
    assert first_params["frontier_ids"] == ["ent-1"]
    assert second_params["frontier_ids"] == ["neighbor-1", "neighbor-2"]
    assert second_params["seen_ids"] == ["ent-1", "neighbor-1", "neighbor-2"]
    assert first_params["relationship_types"] == ["DERIVED_FROM", "LEADS_TO"]
    query = _sql_text(_executed_args(execute)[0])
    assert "-[r]->(n)" in query
    assert "label(r) IN $relationship_types" in query
    assert query.count("e.tenant_id = $tenant_id") == 2
    assert query.count("n.tenant_id = $tenant_id") == 2
    assert query.count("r.tenant_id = $tenant_id") == 2
    assert "|" not in query
    assert 'COLLATE "C" AS vertex_id' in query
    assert "ORDER BY vertex_id" in query
    assert "LIMIT %s" in query
    assert "$max_vertices" not in query


@pytest.mark.anyio
async def test_get_entity_k_hop_neighbors_error_handling(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Verifies error handling when executing K-hop queries."""
    mock_conn = _ConnectionMock()
    mock_conn.cursor.side_effect = RuntimeError("Query error")
    mock_postgres_client.tenant_connection.return_value = nullcontext(
        mock_conn.connection
    )

    store = GraphStore(mock_postgres_client.client, postgres_config)
    with pytest.raises(GraphOperationError, match="get_entity_k_hop_neighbor"):
        await store.get_entity_k_hop_neighbors(
            "ent-1", 1, 2, 5, ["DERIVED_FROM"], "tenant-1"
        )


@pytest.mark.anyio
async def test_get_entity_k_hop_neighbors_keeps_deeper_candidates(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Retains intermediate vertices when the minimum depth exceeds one."""
    execute = AsyncMock()
    fetchall = AsyncMock(
        side_effect=[
            [("neighbor-1",), ("neighbor-2",)],
            [("neighbor-3",)],
        ]
    )
    mock_cursor = MagicMock(execute=execute, fetchall=fetchall)
    mock_conn = _ConnectionMock()
    mock_conn.cursor.return_value = nullcontext(mock_cursor)
    mock_postgres_client.tenant_connection.return_value = nullcontext(
        mock_conn.connection
    )

    store = GraphStore(mock_postgres_client.client, postgres_config)
    result = await store.get_entity_k_hop_neighbors(
        "ent-1", 2, 2, 2, ["TRIGGERS", "LEADS_TO"], "tenant-1"
    )

    assert result == ["neighbor-3"]
    assert execute.await_count == 2


@pytest.mark.anyio
async def test_get_entity_k_hop_neighbors_caps_results_across_depths(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """The final hop may only fill the result slots left by earlier hops."""
    candidates = iter(
        (
            [("neighbor-a",), ("neighbor-b",)],
            [("neighbor-c",), ("neighbor-d",), ("neighbor-e",)],
        )
    )
    fetchall = AsyncMock()

    async def execute_with_limit(
        _query: object, parameters: tuple[str] | tuple[str, int]
    ) -> None:
        rows = next(candidates)
        fetchall.return_value = (
            rows[: parameters[1]] if len(parameters) == 2 else rows
        )

    execute = AsyncMock(side_effect=execute_with_limit)
    mock_conn = _ConnectionMock()
    mock_conn.cursor.return_value = nullcontext(
        MagicMock(execute=execute, fetchall=fetchall)
    )
    mock_postgres_client.tenant_connection.return_value = nullcontext(
        mock_conn.connection
    )
    store = GraphStore(mock_postgres_client.client, postgres_config)

    result = await store.get_entity_k_hop_neighbors(
        "ent-1", 1, 3, 3, ["TRIGGERS", "LEADS_TO"], "tenant-1"
    )

    assert result == ["neighbor-a", "neighbor-b", "neighbor-c"]
    assert execute.await_count == 2


@pytest.mark.anyio
async def test_causal_graph_rejects_invalid_bounds(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Prevents invalid traversal and event limits from reaching AGE."""
    store = GraphStore(mock_postgres_client.client, postgres_config)

    with pytest.raises(GraphOperationError, match="invalid traversal bounds"):
        await store.get_entity_k_hop_neighbors(
            "ent-1", 1, 0, 10, ["DERIVED_FROM"], "tenant-1"
        )
    with pytest.raises(GraphOperationError, match="invalid event limit"):
        await store.get_event_ids_for_entities(
            ["ent-1"],
            datetime.now(UTC),
            datetime.now(UTC),
            0,
            ("DERIVED_FROM",),
            "tenant-1",
        )
    at = datetime(2026, 10, 5, tzinfo=UTC)
    naive = at.replace(tzinfo=None)
    with pytest.raises(GraphOperationError, match="invalid graph time bounds"):
        await store.get_entity_k_hop_neighbors(
            "ent-1", 1, 2, 5, ["DERIVED_FROM"], "tenant-1", as_of=naive
        )
    for lower, upper in ((at, naive), (naive, at), (at.replace(day=6), at)):
        with pytest.raises(
            GraphOperationError, match="invalid graph time bounds"
        ):
            await store.get_event_ids_for_entities(
                ["ent-1"], lower, upper, 5, ("DERIVED_FROM",), "tenant-1"
            )
    mock_postgres_client.tenant_connection.assert_not_called()


@pytest.mark.anyio
async def test_get_event_ids_for_entities_routing(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Verifies that multi-entity contextual query loops aggregate values accurately."""
    execute = AsyncMock()
    # PostgreSQL already decoded the agtype string. Quotes in an ID are data.
    fetchall = AsyncMock(
        return_value=[('"ev-123"',), ("ev-123",), ("ev-456",), (None,)]
    )
    mock_cursor = MagicMock(execute=execute, fetchall=fetchall)

    mock_conn = _ConnectionMock()
    mock_conn.cursor.return_value = nullcontext(mock_cursor)
    mock_postgres_client.tenant_connection.return_value = nullcontext(
        mock_conn.connection
    )

    store = GraphStore(mock_postgres_client.client, postgres_config)

    empty_res = await store.get_event_ids_for_entities(
        [], datetime.now(), datetime.now(), 10, ("E",), "tenant-1"
    )
    assert empty_res == []

    class RepeatedHour(tzinfo):
        """Two occurrences of the same hour, independent of system tzdata."""

        def utcoffset(self, dt: datetime | None) -> timedelta:
            return timedelta(hours=-5 if dt and dt.fold else -4)

    before = datetime(2026, 11, 1, 1, 45, tzinfo=RepeatedHour())
    after = before.replace(minute=15, fold=1)
    with pytest.raises(GraphOperationError, match="invalid graph time bounds"):
        await store.get_event_ids_for_entities(
            ["ent-1"], after, before, 10, ("DERIVED_FROM",), "tenant-1"
        )
    res = await store.get_event_ids_for_entities(
        ["ent-1"],
        before,
        after,
        10,
        ("DERIVED_FROM",),
        "tenant-1",
    )
    assert res == ['"ev-123"', "ev-123", "ev-456"]
    query = _sql_text(_executed_args(execute)[0])
    assert "(ev:Event)" in query
    assert "label(r) IN $relationship_types" in query
    assert "|" not in query
    assert "LIMIT 10" in query
    assert "$max_events" not in query
    assert "ORDER BY event_id" in query


@pytest.mark.anyio
async def test_get_event_ids_for_entities_error_handling(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Verifies error handling when looking up event IDs for entities."""
    mock_conn = _ConnectionMock()
    mock_conn.cursor.side_effect = RuntimeError("Execution aborted")
    mock_postgres_client.tenant_connection.return_value = nullcontext(
        mock_conn.connection
    )

    store = GraphStore(mock_postgres_client.client, postgres_config)
    with pytest.raises(GraphOperationError, match="get_event_ids_for_entities"):
        await store.get_event_ids_for_entities(
            ["e"],
            datetime.now(UTC),
            datetime.now(UTC),
            5,
            ("DERIVED_FROM",),
            "tenant-1",
        )


@pytest.mark.anyio
async def test_insert_event_lifecycle(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Validates atomic operations for concurrent vertices and hyper-table insertions."""
    mock_conn = _ConnectionMock()
    mock_conn.transaction.return_value = nullcontext()
    mock_postgres_client.tenant_connection.return_value = nullcontext(
        mock_conn.connection
    )

    store = GraphStore(mock_postgres_client.client, postgres_config)
    event = DummyEventRecord(
        event_id="ev-1",
        tenant_id="tenant-1",
        event_type=DummyEventType.OBSERVATION,
        timestamp=datetime.now(UTC),
        location_coords=[48.85, 2.35],
        properties={"severity": "high"},
    )

    with patch.object(
        store, "ensure_vertex_on_connection", new_callable=AsyncMock
    ) as mock_vertex_conn:
        await store.insert_event(event)
        mock_vertex_conn.assert_called_once()
        assert mock_conn.execute.call_count == 1


@pytest.mark.anyio
async def test_insert_event_error_wrapping(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Verifies error handling during event insertions."""
    mock_conn = _ConnectionMock()
    mock_conn.transaction.side_effect = RuntimeError("Crash")
    mock_postgres_client.tenant_connection.return_value = nullcontext(
        mock_conn.connection
    )

    store = GraphStore(mock_postgres_client.client, postgres_config)
    event = DummyEventRecord(
        event_id="e",
        tenant_id="t",
        event_type=DummyEventType.OBSERVATION,
        timestamp=datetime.now(),
        location_coords=None,
        properties={},
    )
    with pytest.raises(GraphOperationError, match="insert_event"):
        await store.insert_event(event)


@pytest.mark.anyio
async def test_link_entity_to_event_helper(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Verifies shorthand directional relational linkage wrapper pathways."""
    store = GraphStore(mock_postgres_client.client, postgres_config)
    with patch.object(
        store, "create_edge", new_callable=AsyncMock
    ) as mock_create_edge:
        await store.link_entity_to_event("entity-1", "event-9", "tenant-x")
        mock_create_edge.assert_called_once()


@pytest.mark.anyio
async def test_upsert_entity_observation_pipeline(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Verifies execution ordering and mapping accuracy across compound state operations."""
    mock_conn = _ConnectionMock()
    store = GraphStore(mock_postgres_client.client, postgres_config)

    vertex = DummyGraphVertex("v-1", "Entity", "tenant-1", {})
    event = DummyEventRecord(
        "ev-1", "tenant-1", DummyEventType.OBSERVATION, datetime.now(), None, {}
    )

    with (
        patch.object(
            store, "insert_event_on_connection", new_callable=AsyncMock
        ) as m_ev,
        patch.object(
            store, "ensure_vertex_on_connection", new_callable=AsyncMock
        ) as m_vx,
        patch.object(
            store, "create_edge_on_connection", new_callable=AsyncMock
        ) as m_ed,
        patch.object(
            store, "insert_entity_state_on_connection", new_callable=AsyncMock
        ) as m_st,
    ):
        await store.upsert_entity_observation_on_connection(
            mock_conn.connection,
            vertex=vertex,
            event=event,
            edge_type="SAW",
            state_type="metrics",
            state_value={"val": 1},
        )
        m_ev.assert_called_once()
        m_vx.assert_called_once()
        m_ed.assert_called_once()
        m_st.assert_called_once()


@pytest.mark.anyio
async def test_insert_entity_state_geometry_resolution(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Ensures spatial point strings are extracted when coordinates exist."""
    mock_conn = _ConnectionMock()
    mock_conn.transaction.return_value = nullcontext()
    mock_postgres_client.tenant_connection.return_value = nullcontext(
        mock_conn.connection
    )

    store = GraphStore(mock_postgres_client.client, postgres_config)
    state = DummyEntityStateRecord(
        entity_id="ent-1",
        event_id="ev-1",
        state_type="loc",
        state_value={"lat": 48.85, "lon": 2.35},
        event_time=datetime.now(),
        tenant_id="t",
    )

    await store.insert_entity_state(state)
    _, parameters = _executed_args(mock_conn.execute)
    assert isinstance(parameters, tuple)
    assert "SRID=4326;POINT(2.35 48.85)" in parameters


@pytest.mark.anyio
@pytest.mark.parametrize("explicit_state_target", [False, True])
async def test_insert_entity_states_batch_execution(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
    explicit_state_target: bool,
) -> None:
    """Preserves each state's live receipt alongside its admitted proposal."""
    rows: list[tuple[str, str, str, str, str | None, datetime, str]] = []

    async def write_states(
        _query: object,
        params: list[tuple[str, str, str, str, str | None, datetime, str]],
    ) -> None:
        rows.extend(params)

    executemany = AsyncMock(side_effect=write_states)
    mock_cursor = MagicMock(executemany=executemany)
    mock_conn = _ConnectionMock()
    mock_conn.cursor.return_value = nullcontext(mock_cursor)
    mock_conn.transaction.return_value = nullcontext()
    mock_postgres_client.tenant_connection.return_value = nullcontext(
        mock_conn.connection
    )

    store = GraphStore(mock_postgres_client.client, postgres_config)

    await store.insert_entity_states_batch([])
    executemany.assert_not_awaited()

    state = DummyEntityStateRecord(
        entity_id="ent-1",
        event_id="ev-1",
        state_type="loc",
        state_value={"lat": 10, "lon": 20},
        event_time=datetime.now(),
        tenant_id="t-1",
    )
    if explicit_state_target:
        with patch(
            "galadril_vision.common.eskg.scoped_instance_id",
            return_value="state-a",
        ) as scope_instance:
            await store.insert_entity_states_batch_on_connection(
                mock_conn.connection,
                [state],
                expected_tenant_id="t-1",
                gol_target="example::SpatialState",
                business_values=[({"name": "Entity"}, "business-receipt")],
            )
        scope_instance.assert_called_once_with(
            f"state:ent-1:ev-1:loc:{state.event_time.isoformat()}"
        )
    else:
        await store.insert_entity_states_batch([state])

    executemany.assert_awaited_once()
    (row,) = rows
    assert row[:3] == ("ent-1", "ev-1", "loc")
    assert row[4:] == ("SRID=4326;POINT(20 10)", state.event_time, "t-1")
    payload = TypeAdapter(dict[str, JsonValue]).validate_json(row[3])
    if explicit_state_target:
        assert payload == {
            "lat": 10,
            "lon": 20,
            "gol_value": {"name": "Entity"},
            "gol_receipt": "business-receipt",
            "gol_state_symbol_key": "example::SpatialState",
            "gol_state_id": "state-a",
            "gol_state_value": {
                "lat": "10",
                "lon": "20",
                "entity_id": "ent-1",
                "event_id": "ev-1",
                "state_type": "loc",
                "event_time": state.event_time.isoformat(),
                "tenant_id": "t-1",
            },
            "gol_state_receipt": "unit-receipt",
        }
    else:
        assert payload == {
            "lat": 10,
            "lon": 20,
            "gol_value": {"lat": 10, "lon": 20},
            "gol_receipt": "unit-receipt",
        }


@pytest.mark.anyio
async def test_batch_without_derived_receipt_cannot_write_state(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Refuses a derived row if the live write scope supplies no receipt."""

    @asynccontextmanager
    async def without_receipt(
        effects: list[GolEffect], **_kwargs: object
    ) -> AsyncGenerator[tuple[None, ...]]:
        yield tuple(None for _ in effects)

    conn = _ConnectionMock()
    conn.cursor.return_value = nullcontext(MagicMock(executemany=AsyncMock()))
    store = GraphStore(mock_postgres_client.client, postgres_config)
    state = EntityStateRecord("ent", "evt", "loc", {}, datetime.now(UTC), "t-1")

    with (
        patch(
            "galadril_vision.connectors.postgres.graph.protected_gol_effects",
            new=without_receipt,
        ),
        pytest.raises(
            GraphOperationError, match="GOL state receipt unavailable"
        ),
    ):
        await store.insert_entity_states_batch_on_connection(
            conn.connection, [state], expected_tenant_id="t-1"
        )

    conn.cursor.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("owns_connection", [False, True])
async def test_state_batch_rejects_mixed_tenants_before_admission(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
    owns_connection: bool,
) -> None:
    """Keeps foreign state evidence out of the selected tenant's GOL scope."""
    store = GraphStore(mock_postgres_client.client, postgres_config)
    conn = _ConnectionMock()
    observed_at = datetime.now(UTC)
    states = [
        EntityStateRecord("ent", "evt", "loc", {}, observed_at, "t-1"),
        EntityStateRecord("ent", "evt", "loc", {}, observed_at, "t-2"),
    ]

    with (
        patch(
            "galadril_vision.connectors.postgres.graph.protected_gol_effects",
            side_effect=AssertionError("mixed tenant batch reached admission"),
        ) as admit,
        pytest.raises(ValueError, match="tenant mismatch"),
    ):
        if owns_connection:
            await store.insert_entity_states_batch(states)
        else:
            await store.insert_entity_states_batch_on_connection(
                conn.connection, states, expected_tenant_id="t-1"
            )

    admit.assert_not_called()
    mock_postgres_client.tenant_connection.assert_not_called()
    conn.cursor.assert_not_called()


@pytest.fixture
def anyio_backend() -> str:
    """Runs async contracts on the production asyncio backend."""
    return "asyncio"


@pytest.mark.anyio
async def test_causal_edge_denial_does_not_open_a_transaction(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    store = GraphStore(mock_postgres_client.client, postgres_config)
    with (
        patch(
            "galadril_vision.connectors.postgres.graph.protected_gol_state_effect",
            new=protected_gol_state_effect,
        ),
        pytest.raises(GolDenied),
    ):
        await store.upsert_causal_link(
            "a", "b", {"inference_id": "one"}, "tenant-a"
        )
    mock_postgres_client.tenant_connection.assert_not_called()


@asynccontextmanager
async def _unit_scope(**_kwargs: object) -> AsyncGenerator[str]:
    """Supplies a unit transport scope without claiming an authorization decision."""
    yield "unit-receipt"


@asynccontextmanager
async def _unit_batch(
    effects: list[GolEffect], **_kwargs: object
) -> AsyncGenerator[tuple[str, ...]]:
    yield tuple("unit-receipt" for _ in effects)


def _unit_state_effect(**kwargs: object) -> GolEffect:
    return GolEffect.model_validate(
        {
            key: value
            for key, value in kwargs.items()
            if key not in {"tenant_id", "derived"}
        }
        | {"target": "tests.scope::Value"}
    )


@pytest.fixture(autouse=True)
def _admitted_sql_transport() -> Iterator[None]:
    """Keeps SQL-shape assertions separate from the real denial boundary tests."""
    with (
        patch(
            "galadril_vision.connectors.postgres.graph.protected_gol_state_effect",
            new=_unit_scope,
        ),
        patch(
            "galadril_vision.connectors.postgres.graph.protected_gol_effect",
            new=_unit_scope,
        ),
        patch(
            "galadril_vision.connectors.postgres.graph.protected_gol_effects",
            new=_unit_batch,
        ),
        patch(
            "galadril_vision.connectors.postgres.graph.make_gol_state_effect",
            new=_unit_state_effect,
        ),
    ):
        yield


@pytest.mark.anyio
async def test_vertex_sql_is_inside_the_live_effect_scope(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """A preliminary decision cannot protect a later AGE mutation."""
    held = False

    @asynccontextmanager
    async def scope(**_kwargs: object) -> AsyncGenerator[str]:
        nonlocal held
        held = True
        try:
            yield "unit-receipt"
        finally:
            held = False

    conn = _ConnectionMock(row=("record",))

    async def execute(*_args: object) -> _QueryResult:
        assert held, "AGE SQL escaped its live permit"
        return conn.result

    conn.execute.side_effect = execute
    with patch(
        "galadril_vision.connectors.postgres.graph.protected_gol_state_effect",
        new=scope,
        create=True,
    ):
        await GraphStore(
            mock_postgres_client.client, postgres_config
        ).ensure_vertex_on_connection(
            conn.connection,
            GraphVertex(
                "record",
                "Entity",
                "tenant-a",
                {"gol_value": {}, "gol_receipt": "unit-receipt"},
            ),
        )
    assert not held
    assert conn.execute.await_count == 3


@pytest.mark.anyio
async def test_existing_typed_business_value_cannot_be_replaced(
    mock_postgres_client: _PostgresClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Omitting a protected field cannot replace an already typed instance."""
    from galadril_ontology import GolSymbolKind
    from galadril_vision.common.eskg import GolReference

    reference = GolReference(
        tenant_id="tenant-a",
        ontology_id="test.rules",
        ontology_version="1.0.0",
        source_revision="a" * 40,
        generation_id="b" * 32,
        symbol_key="test.rules::Record",
        symbol_kind=GolSymbolKind.ENTITY,
    )
    conn = _ConnectionMock()
    conn.result.fetchall = AsyncMock(
        return_value=[
            (
                "Entity",
                reference.model_dump(mode="json"),
                {"public": "old", "protected": "secret"},
            )
        ]
    )
    vertex = GraphVertex(
        "record",
        "Entity",
        "tenant-a",
        {"gol_value": {"public": "new"}, "gol_receipt": "unit-receipt"},
        reference,
    )
    with pytest.raises(GraphOperationError, match="conflict"):
        await GraphStore(
            mock_postgres_client.client, postgres_config
        ).ensure_vertex_on_connection(conn.connection, vertex)
    assert conn.execute.await_count == 2


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
