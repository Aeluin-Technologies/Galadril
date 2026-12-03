"""Unit tests targeting transactional reliable outbox dispatch loops and backoff mechanisms."""

import asyncio
from contextlib import nullcontext
from typing import NamedTuple
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import orjson
import pytest
from galadril_vision.common.config import (
    KafkaConnectorConfig,
    SpiceDBConnectorConfig,
)
from galadril_vision.common.exceptions import TenantIsolationError
from galadril_vision.connectors.authz.outbox import (
    AuthzOutboxFlusher,
    OutboxRow,
    _compute_backoff,
)
from galadril_vision.connectors.authz.spicedb import SpiceDBWriter
from galadril_vision.connectors.kafka.producer import KafkaJsonProducer


class MockDependencies(NamedTuple):
    spicedb_cfg: SpiceDBConnectorConfig
    kafka_cfg: KafkaConnectorConfig
    dlq_producer: KafkaJsonProducer
    writer: SpiceDBWriter
    produce_json: AsyncMock
    write_relationships: AsyncMock


def _mock_connection() -> tuple[MagicMock, AsyncMock]:
    """Expose the SQL call mock alongside the connection used by the flusher."""
    execute = AsyncMock()
    connection = MagicMock(
        execute=execute,
        transaction=MagicMock(return_value=nullcontext()),
    )
    return connection, execute


@pytest.fixture
def mock_dependencies() -> MockDependencies:
    """Supply configured connectors with explicit backend call mocks."""
    spicedb_cfg = SpiceDBConnectorConfig(
        endpoint="localhost:50051",
        token="test",
        max_local_retries=2,
        base_retry_ms=50,
        max_retry_ms=200,
    )
    kafka_cfg = KafkaConnectorConfig(
        brokers=["localhost:9092"],
        schema_registry="http://localhost:8081",
        consumer_group="test",
    )
    produce_json = AsyncMock()
    write_relationships = AsyncMock()
    return MockDependencies(
        spicedb_cfg,
        kafka_cfg,
        MagicMock(spec=KafkaJsonProducer, produce_json=produce_json),
        MagicMock(spec=SpiceDBWriter, write_relationships=write_relationships),
        produce_json,
        write_relationships,
    )


def test_exponential_backoff_calculations() -> None:
    """Confirms calculation variations stay bound inside predefined limits."""
    for attempt in (-1, 0, 1, 2, 4, 30, 10_000):
        delay = _compute_backoff(base_ms=10, max_ms=100, attempt=attempt)
        assert 0 <= delay <= 100


def test_split_reference_fallbacks(mock_dependencies: MockDependencies) -> None:
    """Validates string decomposition rules and warning overrides for flat text entries."""
    spicedb_cfg, kafka_cfg, dlq_producer, writer, _, _ = mock_dependencies
    flusher = AuthzOutboxFlusher(
        spicedb_cfg=spicedb_cfg,
        kafka_cfg=kafka_cfg,
        dlq_producer=dlq_producer,
        writer=writer,
        subject_normalization_type="group",
    )

    t_type, t_id = flusher._split_reference("admin_team", "subject")
    assert t_type == "group"
    assert t_id == "admin_team"

    with pytest.raises(
        TenantIsolationError, match="subject reference is malformed"
    ):
        flusher_no_fallback = AuthzOutboxFlusher(
            spicedb_cfg=spicedb_cfg,
            kafka_cfg=kafka_cfg,
            dlq_producer=dlq_producer,
            writer=writer,
        )
        flusher_no_fallback._split_reference("untyped_value", "subject")

    with pytest.raises(
        TenantIsolationError, match="resource reference is incomplete"
    ):
        flusher._split_reference("resource:", "resource")


def test_scope_resource_routing_rules(
    mock_dependencies: MockDependencies,
) -> None:
    """Verifies prefix generation mappings for multi-tenant containment contexts."""
    spicedb_cfg, kafka_cfg, dlq_producer, writer, _, _ = mock_dependencies
    flusher = AuthzOutboxFlusher(
        spicedb_cfg=spicedb_cfg,
        kafka_cfg=kafka_cfg,
        dlq_producer=dlq_producer,
        writer=writer,
    )

    assert flusher._scope_resource("t1", "file:t1/doc.pdf") == "file:t1/doc.pdf"
    with pytest.raises(
        TenantIsolationError, match="not explicitly tenant scoped"
    ):
        flusher._scope_resource("t1", "file:plain_id")

    with pytest.raises(
        TenantIsolationError, match="not explicitly tenant scoped"
    ):
        flusher._scope_resource("t1", "file:t2/stolen_doc")


def test_parse_tuples_data_types(mock_dependencies: MockDependencies) -> None:
    """Asserts accurate transformation maps regardless of string, byte, or raw payload encodings."""
    spicedb_cfg, kafka_cfg, dlq_producer, writer, _, _ = mock_dependencies
    flusher = AuthzOutboxFlusher(
        spicedb_cfg=spicedb_cfg,
        kafka_cfg=kafka_cfg,
        dlq_producer=dlq_producer,
        writer=writer,
    )

    raw_list = [
        {
            "object": "project:t1/p1",
            "permission": "read",
            "principal": "user:bob",
        }
    ]

    encoded = orjson.dumps(raw_list)
    for payload, expected_relation, expected_subject in (
        (encoded, "read", "user:bob"),
        (encoded.decode(), "read", "user:bob"),
        (bytearray(encoded), "read", "user:bob"),
        (memoryview(encoded), "read", "user:bob"),
        (
            [
                {
                    "resource": "project:t1/p1",
                    "relation": "reader",
                    "subject": "group:t1#member",
                }
            ],
            "reader",
            "group:t1#member",
        ),
    ):
        (parsed,) = flusher._parse_tuples(tuples_json=payload, tenant_id="t1")
        assert parsed.relation == expected_relation
        assert parsed.subject == expected_subject

    for payload, message in (
        (None, "tuples_json is missing"),
        ('"not_a_list"', "tuples_json must be a list"),
        ([0], "must be an object"),
        ([{"resource": "project:t1/p1", "relation": "reader"}], "incomplete"),
        ([], "contains no valid tuples"),
    ):
        with pytest.raises(TenantIsolationError, match=message):
            flusher._parse_tuples(tuples_json=payload, tenant_id="t1")


@pytest.mark.anyio
async def test_claim_due_rows_success_and_poison_pill(
    mock_dependencies: MockDependencies,
) -> None:
    """Verifies row lease state machine cycles and poison-pill diversion routing for bad records."""
    spicedb_cfg, kafka_cfg, dlq_producer, writer, _, _ = mock_dependencies
    flusher = AuthzOutboxFlusher(
        spicedb_cfg=spicedb_cfg,
        kafka_cfg=kafka_cfg,
        dlq_producer=dlq_producer,
        writer=writer,
    )

    mock_res = MagicMock()
    mock_res.fetchall = AsyncMock(
        return_value=[
            (
                10,
                "t1",
                "obj_1",
                b'[{"object":"doc:t1/1","relation":"owner","user":"user:a"}]',
                0,
            ),
            (20, "t1", "obj_2", b"invalid_json_bytes", 1),
        ]
    )

    mock_conn, execute = _mock_connection()
    execute.return_value = mock_res

    rows = await flusher._claim_due_rows(conn=mock_conn, limit=5)

    assert len(rows) == 1
    assert rows[0].id == 10
    mock_dependencies.produce_json.assert_awaited_once_with(
        topic=ANY, key="t1:obj_2", payload=ANY
    )
    execute.assert_any_await(ANY, (20, "t1"))


@pytest.mark.anyio
async def test_flush_one_success_path(
    mock_dependencies: MockDependencies,
) -> None:
    """Confirms database row deletions are triggered immediately upon successful transmissions."""
    spicedb_cfg, kafka_cfg, dlq_producer, writer, _, _ = mock_dependencies
    flusher = AuthzOutboxFlusher(
        spicedb_cfg=spicedb_cfg,
        kafka_cfg=kafka_cfg,
        dlq_producer=dlq_producer,
        writer=writer,
    )

    mock_conn, execute = _mock_connection()

    row = OutboxRow(
        id=1, tenant_id="t1", object_id="obj", tuples=[], attempts=0
    )
    await flusher._flush_one(conn=mock_conn, row=row)

    mock_dependencies.write_relationships.assert_awaited_once_with("t1", [])
    execute.assert_awaited_once_with(
        "DELETE FROM authz_outbox WHERE id = %s AND tenant_id = %s", (1, "t1")
    )


@pytest.mark.anyio
async def test_flush_one_retry_and_dlq_fallback(
    mock_dependencies: MockDependencies,
) -> None:
    """Validates retry tracking step escalations leading up to a structural DLQ eviction."""
    spicedb_cfg, kafka_cfg, dlq_producer, writer, _, _ = mock_dependencies
    mock_dependencies.write_relationships.side_effect = Exception(
        "SpiceDB Unavailable"
    )

    flusher = AuthzOutboxFlusher(
        spicedb_cfg=spicedb_cfg,
        kafka_cfg=kafka_cfg,
        dlq_producer=dlq_producer,
        writer=writer,
    )

    mock_conn, execute = _mock_connection()

    low_attempt_row = OutboxRow(
        id=10, tenant_id="t1", object_id="o", tuples=[], attempts=0
    )
    await flusher._flush_one(conn=mock_conn, row=low_attempt_row)
    execute.assert_awaited_with(ANY, (1, ANY, 10, "t1"))

    execute.reset_mock()
    max_attempt_row = OutboxRow(
        id=20, tenant_id="t1", object_id="o", tuples=[], attempts=2
    )
    await flusher._flush_one(conn=mock_conn, row=max_attempt_row)

    mock_dependencies.produce_json.assert_awaited_once()
    execute.assert_awaited_with(ANY, (3, ANY, 20, "t1"))


@pytest.mark.anyio
async def test_run_forever_loop_execution(
    mock_dependencies: MockDependencies,
) -> None:
    """Validates graceful termination behavior of continuous execution environments via stop flags."""
    spicedb_cfg, kafka_cfg, dlq_producer, writer, _, _ = mock_dependencies
    flusher = AuthzOutboxFlusher(
        spicedb_cfg=spicedb_cfg,
        kafka_cfg=kafka_cfg,
        dlq_producer=dlq_producer,
        writer=writer,
    )

    mock_conn = AsyncMock()
    stop_event = asyncio.Event()
    stop_event.set()

    with patch.object(
        flusher, "_claim_due_rows", return_value=[]
    ) as mock_claim:
        await flusher.run_forever(conn=mock_conn, stop_event=stop_event)
        mock_claim.assert_not_called()


@pytest.fixture
def anyio_backend() -> str:
    """Runs async contracts on the production asyncio backend."""
    return "asyncio"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))


@pytest.mark.anyio
async def test_outbox_failures_do_not_log_private_backend_details(
    mock_dependencies: MockDependencies,
) -> None:
    spicedb_cfg, kafka_cfg, dlq_producer, writer, _, _ = mock_dependencies
    flusher = AuthzOutboxFlusher(
        spicedb_cfg=spicedb_cfg,
        kafka_cfg=kafka_cfg,
        dlq_producer=dlq_producer,
        writer=writer,
    )
    stop = asyncio.Event()

    async def fail(*, conn: object, limit: int) -> list[OutboxRow]:
        stop.set()
        raise RuntimeError("private-principal protected-resource secret-value")

    with (
        patch.object(flusher, "_claim_due_rows", side_effect=fail),
        patch("galadril_vision.connectors.authz.outbox.logger") as telemetry,
        patch(
            "galadril_vision.connectors.authz.outbox.asyncio.sleep",
            new=AsyncMock(),
        ),
    ):
        connection, _ = _mock_connection()
        await flusher.run_forever(conn=connection, stop_event=stop)
    assert "private-principal" not in str(telemetry.mock_calls)
    assert "protected-resource" not in str(telemetry.mock_calls)
    assert "secret-value" not in str(telemetry.mock_calls)
