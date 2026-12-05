"""Verify claimed authorization rows under concurrent PostgreSQL transactions."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from galadril_vision.common.config import (
    KafkaConnectorConfig,
    SpiceDBConnectorConfig,
)
from galadril_vision.connectors.authz.outbox import AuthzOutboxFlusher
from galadril_vision.connectors.authz.spicedb import AuthzTuple, SpiceDBWriter
from galadril_vision.connectors.kafka.producer import KafkaJsonProducer
from galadril_vision.connectors.postgres.models import Base
from psycopg import AsyncConnection
from psycopg.rows import TupleRow
from pydantic import JsonValue
from sqlalchemy.ext.asyncio import create_async_engine
from testcontainers.community.postgres import PostgresContainer

_TENANT = "outbox-test"
_OBJECT = "object"
_NOW = datetime(2026, 1, 1, tzinfo=UTC)
_SPICE = SpiceDBConnectorConfig(endpoint="unused", token="test")
_KAFKA = KafkaConnectorConfig(
    brokers=["unused"],
    schema_registry="http://unused",
    consumer_group="test",
)


@pytest.fixture(scope="module")
def postgres_dsn() -> Iterator[str]:
    with PostgresContainer(
        "postgres:18.6-alpine",
        username="postgres",
        password="postgres",
        dbname="postgres",
        driver=None,
    ) as container:
        yield container.get_connection_url()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class _Operation:
    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def pause(self) -> None:
        self.entered.set()
        await self.release.wait()


class _Writer(SpiceDBWriter):
    def __init__(self, *, failure: bool = False) -> None:
        super().__init__(_SPICE)
        self.operation = _Operation()
        self.failure = failure
        self.subjects: list[str] = []

    async def write_relationships(
        self, tenant_id: str, tuples: list[AuthzTuple]
    ) -> str | None:
        assert tenant_id == _TENANT
        self.subjects.extend(relationship.subject for relationship in tuples)
        await self.operation.pause()
        if self.failure:
            raise RuntimeError("fixture dependency unavailable")
        return "fixture-revision"


class _DeadLetter(KafkaJsonProducer):
    def __init__(self) -> None:
        self.operation = _Operation()
        self.records: list[dict[str, JsonValue]] = []

    async def produce_json(
        self, *, topic: str, key: str, payload: dict[str, JsonValue]
    ) -> None:
        assert topic == "galadril.authz.dlq"
        assert key == f"{_TENANT}:{_OBJECT}"
        self.records.append(payload)
        await self.operation.pause()


async def _recreate_table(dsn: str) -> None:
    table = Base.metadata.tables["authz_outbox"]
    engine = create_async_engine(
        dsn.replace("postgresql://", "postgresql+psycopg://", 1)
    )
    try:
        async with engine.begin() as connection:
            await connection.run_sync(table.drop, checkfirst=True)
            await connection.run_sync(table.create)
    finally:
        await engine.dispose()


def _relationships(subject: str) -> list[dict[str, str]]:
    return [
        {
            "resource": f"raw:{_TENANT}/{_OBJECT}",
            "relation": "reader",
            "subject": subject,
        }
    ]


async def _write_pending(
    connection: AsyncConnection[TupleRow], relationships: list[dict[str, str]]
) -> None:
    # Preserve the sink conflict path, which replaces the payload in place.
    await connection.execute(
        """
        INSERT INTO authz_outbox (tenant_id, object_id, tuples_json, next_retry_at)
        VALUES (%s, %s, %s::jsonb, %s)
        ON CONFLICT (tenant_id, object_id) DO UPDATE
        SET tuples_json = EXCLUDED.tuples_json, updated_at = NOW()
        """,
        (_TENANT, _OBJECT, json.dumps(relationships), _NOW),
    )


async def _pending(
    connection: AsyncConnection[TupleRow],
) -> tuple[object, ...] | None:
    cursor = await connection.execute(
        "SELECT id, tuples_json, attempts, next_retry_at FROM authz_outbox"
    )
    return await cursor.fetchone()


def _worker(
    writer: _Writer, dead_letter: _DeadLetter, *, max_retries: int = 2
) -> AuthzOutboxFlusher:
    return AuthzOutboxFlusher(
        spicedb_cfg=_SPICE.model_copy(
            update={"max_local_retries": max_retries}
        ),
        kafka_cfg=_KAFKA,
        dlq_producer=dead_letter,
        writer=writer,
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "conclusion", ["success", "retry", "dead_letter", "poison"]
)
async def test_consumer_closes_only_the_claimed_row_version(
    postgres_dsn: str, monkeypatch: pytest.MonkeyPatch, conclusion: str
) -> None:
    """A committed overwrite remains pending through every old completion path."""
    current_time = _NOW
    monkeypatch.setattr(
        "galadril_vision.connectors.authz.outbox._utcnow", lambda: current_time
    )
    writer = _Writer(failure=conclusion in {"retry", "dead_letter"})
    dead_letter = _DeadLetter()
    operation = writer.operation
    if conclusion in {"dead_letter", "poison"}:
        writer.operation.release.set()
        operation = dead_letter.operation
    worker = _worker(
        writer, dead_letter, max_retries=1 if conclusion == "dead_letter" else 2
    )
    shutdown = asyncio.Event()
    updated = _relationships("user:second")

    async with (
        await AsyncConnection.connect(postgres_dsn, autocommit=True) as storage,
        await AsyncConnection.connect(
            postgres_dsn, autocommit=True
        ) as consumer,
    ):
        await _recreate_table(postgres_dsn)
        await _write_pending(
            storage,
            [] if conclusion == "poison" else _relationships("user:first"),
        )
        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            run = group.create_task(
                worker.run_forever(conn=consumer, stop_event=shutdown)
            )
            await operation.entered.wait()
            shutdown.set()
            await _write_pending(storage, updated)
            expected = await _pending(storage)
            assert expected is not None
            operation.release.set()
            await run

        assert await _pending(storage) == expected
        current_time += timedelta(seconds=31)
        updated_writer = _Writer()
        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            shutdown.clear()
            run = group.create_task(
                _worker(updated_writer, _DeadLetter()).run_forever(
                    conn=consumer, stop_event=shutdown
                )
            )
            await updated_writer.operation.entered.wait()
            shutdown.set()
            updated_writer.operation.release.set()
            await run

        assert updated_writer.subjects == ["user:second"]
        assert await _pending(storage) is None
        await _write_pending(storage, _relationships("user:third"))
        pending = await _pending(storage)
        assert pending is not None
        assert pending[1] == _relationships("user:third")


@pytest.mark.anyio
async def test_expired_claim_cannot_acknowledge_a_new_consumer_lease(
    postgres_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stale completion cannot delete a new claim even with identical payloads."""
    current_time = _NOW
    monkeypatch.setattr(
        "galadril_vision.connectors.authz.outbox._utcnow", lambda: current_time
    )
    first, second = _Writer(), _Writer()
    first_stop, second_stop = asyncio.Event(), asyncio.Event()

    async with (
        await AsyncConnection.connect(postgres_dsn, autocommit=True) as storage,
        await AsyncConnection.connect(
            postgres_dsn, autocommit=True
        ) as first_conn,
        await AsyncConnection.connect(
            postgres_dsn, autocommit=True
        ) as second_conn,
    ):
        await _recreate_table(postgres_dsn)
        await _write_pending(storage, _relationships("user:member"))
        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            first_run = group.create_task(
                _worker(first, _DeadLetter()).run_forever(
                    conn=first_conn, stop_event=first_stop
                )
            )
            await first.operation.entered.wait()
            current_time += timedelta(seconds=31)
            second_run = group.create_task(
                _worker(second, _DeadLetter()).run_forever(
                    conn=second_conn, stop_event=second_stop
                )
            )
            await second.operation.entered.wait()
            first_stop.set()
            first.operation.release.set()
            await first_run
            assert await _pending(storage) is not None

            second_stop.set()
            second.operation.release.set()
            await second_run

        assert await _pending(storage) is None


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
