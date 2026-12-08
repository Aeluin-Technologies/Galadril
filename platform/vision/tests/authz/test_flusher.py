"""Verifies the transaction outbox through its public worker loop."""

import asyncio
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from unittest.mock import ANY, AsyncMock, MagicMock, Mock, patch

import orjson
import pytest
from galadril_vision.common.config import (
    KafkaConnectorConfig,
    SpiceDBConnectorConfig,
)
from galadril_vision.connectors.authz.outbox import AuthzOutboxFlusher
from galadril_vision.connectors.authz.spicedb import AuthzTuple, SpiceDBWriter
from galadril_vision.connectors.kafka.producer import KafkaJsonProducer

type OutboxRecord = tuple[int, str, str, object, int, str]

_CLAIM_VERSION = "650"
_DLQ_TOPIC = "galadril.authz.dlq"
_VALID_TUPLES = [
    {"resource": "raw:t1/doc", "relation": "reader", "subject": "user:bob"}
]
_EXPECTED_TUPLE = AuthzTuple("t1", "raw:t1/doc", "reader", "user:bob")
_LEGACY_TUPLES = orjson.dumps(
    [{"object": "project:t1/p1", "permission": "read", "principal": "user:bob"}]
)


def _flusher(
    *,
    subject_normalization_type: str | None = None,
    max_local_retries: int = 2,
    base_retry_ms: int = 50,
    max_retry_ms: int = 200,
) -> tuple[AuthzOutboxFlusher, AsyncMock, AsyncMock]:
    """Builds the worker and exposes its two asynchronous I/O calls."""
    write = AsyncMock(return_value=None)
    produce = AsyncMock(return_value=None)
    flusher = AuthzOutboxFlusher(
        spicedb_cfg=SpiceDBConnectorConfig(
            endpoint="localhost:50051",
            token="test",
            max_local_retries=max_local_retries,
            base_retry_ms=base_retry_ms,
            max_retry_ms=max_retry_ms,
        ),
        kafka_cfg=KafkaConnectorConfig(
            brokers=["localhost:9092"],
            schema_registry="http://localhost:8081",
            consumer_group="test",
        ),
        dlq_producer=MagicMock(spec=KafkaJsonProducer, produce_json=produce),
        writer=MagicMock(spec=SpiceDBWriter, write_relationships=write),
        subject_normalization_type=subject_normalization_type,
    )
    return flusher, write, produce


def _connection(execute: AsyncMock) -> MagicMock:
    return MagicMock(
        execute=execute, transaction=MagicMock(return_value=nullcontext())
    )


async def _flush_batch(
    flusher: AuthzOutboxFlusher, rows: list[OutboxRecord]
) -> AsyncMock:
    """Runs one lease and all resulting writes or dead-letter operations."""
    stop = asyncio.Event()

    async def fetch_rows() -> list[OutboxRecord]:
        stop.set()
        return rows

    cursor = MagicMock(fetchall=AsyncMock(side_effect=fetch_rows), rowcount=1)
    execute = AsyncMock(return_value=cursor)
    await flusher.run_forever(
        conn=_connection(execute), batch_size=len(rows), stop_event=stop
    )
    return execute


@pytest.mark.anyio
async def test_claimed_rows_are_written_and_poison_pills_are_removed() -> None:
    """Leases a mixed batch before deleting each written or dead-lettered row."""
    flusher, write, produce = _flusher()
    execute = await _flush_batch(
        flusher,
        [
            (10, "t1", "obj_1", _VALID_TUPLES, 0, _CLAIM_VERSION),
            (20, "t1", "obj_2", b"invalid_json_bytes", 1, _CLAIM_VERSION),
        ],
    )

    write.assert_awaited_once_with("t1", [_EXPECTED_TUPLE])
    produce.assert_awaited_once_with(
        topic=_DLQ_TOPIC, key="t1:obj_2", payload=ANY
    )
    execute.assert_any_await(ANY, (ANY, 2, ANY))
    execute.assert_any_await(ANY, (20, "t1", _CLAIM_VERSION, ANY))
    execute.assert_awaited_with(ANY, (10, "t1", _CLAIM_VERSION, ANY))


@pytest.mark.parametrize(
    ("payload", "resource", "relation", "subject"),
    [
        (_LEGACY_TUPLES, "project:t1/p1", "read", "user:bob"),
        (_LEGACY_TUPLES.decode(), "project:t1/p1", "read", "user:bob"),
        (bytearray(_LEGACY_TUPLES), "project:t1/p1", "read", "user:bob"),
        (memoryview(_LEGACY_TUPLES), "project:t1/p1", "read", "user:bob"),
        (
            [
                {
                    "resource": "project:t1/p1",
                    "relation": "reader",
                    "subject": "group:t1#member",
                }
            ],
            "project:t1/p1",
            "reader",
            "group:t1#member",
        ),
        (
            [
                {
                    "resource": "file:t1/doc.pdf",
                    "relation": "reader",
                    "subject": "admin_team",
                }
            ],
            "file:t1/doc.pdf",
            "reader",
            "group:admin_team",
        ),
    ],
)
@pytest.mark.anyio
async def test_worker_accepts_supported_encodings_and_normalizes_subjects(
    payload: object,
    resource: str,
    relation: str,
    subject: str,
) -> None:
    """Produces identical typed tuples regardless of the database encoding."""
    flusher, write, produce = _flusher(subject_normalization_type="group")
    await _flush_batch(flusher, [(1, "t1", "obj", payload, 0, _CLAIM_VERSION)])

    write.assert_awaited_once_with(
        "t1", [AuthzTuple("t1", resource, relation, subject)]
    )
    produce.assert_not_awaited()


@pytest.mark.parametrize(
    "payload",
    [
        None,
        '"not_a_list"',
        [0],
        [{"resource": "project:t1/p1", "relation": "reader"}],
        [],
        [
            {
                "resource": "project:t1/p1",
                "relation": "reader",
                "subject": "untyped_value",
            }
        ],
        [
            {
                "resource": "resource:",
                "relation": "reader",
                "subject": "user:bob",
            }
        ],
        [
            {
                "resource": "file:plain_id",
                "relation": "reader",
                "subject": "user:bob",
            }
        ],
        [
            {
                "resource": "file:t2/stolen_doc",
                "relation": "reader",
                "subject": "user:bob",
            }
        ],
    ],
)
@pytest.mark.anyio
async def test_worker_dead_letters_invalid_and_foreign_tuples(
    payload: object,
) -> None:
    """Treats parsing failures as poison pills without invoking the writer."""
    flusher, write, produce = _flusher()
    execute = await _flush_batch(
        flusher, [(1, "t1", "obj", payload, 0, _CLAIM_VERSION)]
    )

    write.assert_not_awaited()
    produce.assert_awaited_once_with(
        topic=_DLQ_TOPIC,
        key="t1:obj",
        payload={
            "kind": "authz_outbox_poison_pill",
            "reason": "tuple_parse_failed",
            "outbox_id": 1,
            "tenant_id": "t1",
            "object_id": "obj",
            "tuples_json": payload,
            "ts": ANY,
        },
    )
    execute.assert_awaited_with(ANY, (1, "t1", _CLAIM_VERSION, ANY))


@pytest.mark.parametrize("attempt", [-1, 0, 1, 2, 4, 30, 10_000])
@pytest.mark.anyio
async def test_worker_limits_retry_delay(attempt: int) -> None:
    """Clamps exponential retry jitter for negative and large attempt counts."""
    flusher, write, produce = _flusher(
        max_local_retries=10_001, base_retry_ms=10, max_retry_ms=100
    )
    write.side_effect = RuntimeError("SpiceDB unavailable")
    now = datetime(2026, 1, 1, tzinfo=UTC)

    def highest_delay(_lower: int, upper: int) -> int:
        assert 0 <= upper <= 100
        return upper

    with (
        patch(
            "galadril_vision.connectors.authz.outbox._utcnow", return_value=now
        ),
        patch(
            "galadril_vision.connectors.authz.outbox.random.randint",
            side_effect=highest_delay,
        ),
    ):
        execute = await _flush_batch(
            flusher,
            [(10, "t1", "obj", _VALID_TUPLES, attempt - 1, _CLAIM_VERSION)],
        )

    maximum_retry = 100 if attempt >= 4 else 10 * (2 ** max(0, attempt))
    next_retry = now + timedelta(milliseconds=maximum_retry)
    execute.assert_awaited_with(
        ANY, (attempt, next_retry, 10, "t1", _CLAIM_VERSION, now)
    )
    produce.assert_not_awaited()


@pytest.mark.anyio
async def test_terminal_failure_is_dead_lettered_and_rescheduled() -> None:
    """Keeps a failed row recoverable after local attempts reach the DLQ threshold."""
    flusher, write, produce = _flusher()
    write.side_effect = RuntimeError("SpiceDB unavailable")
    execute = await _flush_batch(
        flusher, [(20, "t1", "obj", _VALID_TUPLES, 2, _CLAIM_VERSION)]
    )

    write.assert_awaited_once_with("t1", [_EXPECTED_TUPLE])
    produce.assert_awaited_once_with(
        topic=_DLQ_TOPIC,
        key="t1:obj",
        payload={
            "kind": "authz_outbox_flush_failed",
            "outbox_id": 20,
            "tenant_id": "t1",
            "object_id": "obj",
            "attempts": 3,
            "error": "Authorization materialization unavailable",
            "tuples": _VALID_TUPLES,
            "ts": ANY,
        },
    )
    execute.assert_awaited_with(ANY, (3, ANY, 20, "t1", _CLAIM_VERSION, ANY))


@pytest.mark.anyio
async def test_timed_out_relationship_write_keeps_the_claim_recoverable() -> (
    None
):
    """A slow SpiceDB write is cancelled, then the exact claimed version is retried."""
    flusher, write, produce = _flusher()
    cancelled = asyncio.Event()

    async def hold_write(_tenant: str, _tuples: list[AuthzTuple]) -> None:
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    write.side_effect = hold_write
    with patch(
        "galadril_vision.connectors.authz.outbox._SPICEDB_WRITE_SECONDS", 0.01
    ):
        execute = await asyncio.wait_for(
            _flush_batch(
                flusher, [(20, "t1", "obj", _VALID_TUPLES, 0, _CLAIM_VERSION)]
            ),
            timeout=1.0,
        )

    assert cancelled.is_set()
    write.assert_awaited_once_with("t1", [_EXPECTED_TUPLE])
    produce.assert_not_awaited()
    execute.assert_awaited_with(ANY, (1, ANY, 20, "t1", _CLAIM_VERSION, ANY))


@pytest.mark.anyio
async def test_cancelled_write_leaves_the_row_leased_for_replay() -> None:
    """A cancelled write leaves disposition to the next lease instead of the DLQ."""
    flusher, write, produce = _flusher()
    writing = asyncio.Event()
    released = asyncio.Event()

    async def hold_write(_tenant: str, _tuples: list[AuthzTuple]) -> None:
        writing.set()
        try:
            await asyncio.Event().wait()
        finally:
            released.set()

    write.side_effect = hold_write
    cursor = MagicMock(
        fetchall=AsyncMock(
            return_value=[(1, "t1", "obj", _VALID_TUPLES, 0, _CLAIM_VERSION)]
        )
    )
    execute = AsyncMock(return_value=cursor)
    worker = asyncio.create_task(
        flusher.run_forever(conn=_connection(execute), batch_size=1)
    )

    try:
        await asyncio.wait_for(writing.wait(), timeout=1.0)
    finally:
        worker.cancel()
        with pytest.raises(asyncio.CancelledError):
            await worker

    assert released.is_set()
    execute.assert_awaited_once_with(ANY, (ANY, 1, ANY))
    write.assert_awaited_once_with("t1", [_EXPECTED_TUPLE])
    produce.assert_not_awaited()


@pytest.mark.anyio
async def test_already_stopped_worker_does_not_claim_rows() -> None:
    """Leaves the database untouched when shutdown precedes startup."""
    execute = AsyncMock()
    stop = asyncio.Event()
    stop.set()

    flusher, _, _ = _flusher()
    await flusher.run_forever(conn=_connection(execute), stop_event=stop)

    execute.assert_not_awaited()


@pytest.mark.anyio
async def test_outbox_failures_do_not_log_private_backend_details() -> None:
    """Reports only bounded failure details from the database boundary."""
    stop = asyncio.Event()

    async def fail(*_args: object) -> None:
        stop.set()
        raise RuntimeError("private-principal protected-resource secret-value")

    execute = AsyncMock(side_effect=fail)
    sleep = AsyncMock()
    log_error = Mock()
    telemetry = Mock(error=log_error)
    flusher, _, _ = _flusher()
    with (
        patch("galadril_vision.connectors.authz.outbox.logger", telemetry),
        patch("galadril_vision.connectors.authz.outbox.asyncio.sleep", sleep),
    ):
        await flusher.run_forever(conn=_connection(execute), stop_event=stop)

    assert "private-principal" not in str(telemetry.mock_calls)
    assert "protected-resource" not in str(telemetry.mock_calls)
    assert "secret-value" not in str(telemetry.mock_calls)
    log_error.assert_called_once_with(
        "authz_outbox_loop_failed", outcome="unavailable"
    )
    sleep.assert_awaited_once_with(1.0)


@pytest.fixture
def anyio_backend() -> str:
    """Runs async contracts on the production asyncio backend."""
    return "asyncio"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
