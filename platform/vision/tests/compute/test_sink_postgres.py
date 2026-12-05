"""Verify cancellation and replay after real PostgreSQL sink writes."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Iterator, Sequence
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from galadril_ontology import GolEffect
from galadril_vision.common.config import PostgresConnectorConfig
from galadril_vision.common.types import EventRecord
from galadril_vision.compute.tasks import (
    PostgresRuntimeState,
    PostgresStores,
    sink_to_db_batch,
)
from galadril_vision.connectors.postgres.client import PostgresClient
from galadril_vision.connectors.postgres.graph import GraphStore
from galadril_vision.connectors.postgres.models import Base
from galadril_vision.connectors.postgres.vector import VectorStore
from psycopg import AsyncConnection
from psycopg.rows import TupleRow
from sqlalchemy.ext.asyncio import create_async_engine
from testcontainers.community.postgres import PostgresContainer

_TENANT = "sink-test"
_RECORD = "object"
_SOURCE = f"raw:{_TENANT}/{_RECORD}"


@pytest.fixture(scope="module")
def postgres() -> Iterator[tuple[str, PostgresConnectorConfig]]:
    with PostgresContainer(
        "postgres:18.6-alpine",
        username="postgres",
        password="postgres",
        dbname="postgres",
        driver=None,
    ) as container:
        hostname = container.get_container_host_ip()
        port = container.get_exposed_port(5432)
        yield (
            container.get_connection_url(),
            PostgresConnectorConfig(
                database="postgres",
                host=f"{hostname}:{port}",
                user="sink_worker",
                password="sink-test",
                min_connections=1,
                max_connections=1,
            ),
        )


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def _prepare_schema(dsn: str) -> None:
    engine = create_async_engine(
        dsn.replace("postgresql://", "postgresql+psycopg://", 1)
    )
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.tables["authz_outbox"].create)
            await conn.exec_driver_sql(
                "CREATE TABLE sink_event (id text PRIMARY KEY, tenant text NOT NULL)"
            )
            await conn.exec_driver_sql(
                "CREATE ROLE sink_worker LOGIN PASSWORD 'sink-test'"
            )
            await conn.exec_driver_sql(
                "GRANT SELECT, INSERT, UPDATE ON sink_event, authz_outbox "
                "TO sink_worker"
            )
            await conn.exec_driver_sql(
                "GRANT USAGE ON SEQUENCE authz_outbox_id_seq TO sink_worker"
            )
            await conn.exec_driver_sql(
                "ALTER TABLE authz_outbox ENABLE ROW LEVEL SECURITY"
            )
            await conn.exec_driver_sql(
                "CREATE POLICY sink_tenant ON authz_outbox TO sink_worker "
                "USING (tenant_id = current_setting('app.tenant_id', true))"
            )
    finally:
        await engine.dispose()


async def _read_committed_rows(
    conn: AsyncConnection[TupleRow],
) -> tuple[list[TupleRow], list[TupleRow]]:
    events = await conn.execute("SELECT id, tenant FROM sink_event")
    outbox = await conn.execute(
        "SELECT tenant_id, object_id, tuples_json FROM authz_outbox"
    )
    return await events.fetchall(), await outbox.fetchall()


@pytest.mark.anyio
async def test_sink_cancellation_rolls_back_outbox_and_replay_is_idempotent(
    postgres: tuple[str, PostgresConnectorConfig],
) -> None:
    admin_dsn, config = postgres
    await _prepare_schema(admin_dsn)

    writes_started = asyncio.Event()
    release = asyncio.Event()
    permit_held = False
    event_ids: list[str] = []

    @asynccontextmanager
    async def retain_permit(
        effects: Sequence[GolEffect], *, tenant_id: str
    ) -> AsyncGenerator[tuple[str, ...]]:
        nonlocal permit_held
        assert tenant_id == _TENANT
        assert len(effects) == 1
        permit_held = True
        try:
            yield ("fixture-receipt",)
        finally:
            permit_held = False

    async def write_event(
        conn: AsyncConnection[TupleRow], event: EventRecord
    ) -> None:
        assert permit_held
        assert event.properties["gol_receipt"] == "fixture-receipt"
        await conn.execute(
            "INSERT INTO sink_event (id, tenant) VALUES (%s, %s) "
            "ON CONFLICT DO NOTHING",
            (event.event_id, event.tenant_id),
        )
        event_ids.append(event.event_id)

    async def wait_after_writes(
        conn: AsyncConnection[TupleRow], *_args: object, **_kwargs: object
    ) -> None:
        assert permit_held
        cursor = await conn.execute(
            "SELECT count(*) FROM authz_outbox WHERE object_id = %s",
            (_RECORD,),
        )
        assert await cursor.fetchone() == (1,)
        writes_started.set()
        await release.wait()

    client = PostgresClient(config)
    graph = MagicMock(
        spec=GraphStore,
        insert_event_on_connection=write_event,
        insert_entity_states_batch_on_connection=AsyncMock(),
    )
    vector = MagicMock(
        spec=VectorStore,
        store_embeddings_batch_on_connection=wait_after_writes,
    )
    state = PostgresRuntimeState(stores=PostgresStores(client, vector, graph))

    async def deliver() -> list[bool]:
        return await sink_to_db_batch(
            state=state,
            postgres_config=config,
            resolved_items=[[{}]],
            record_ids=[_RECORD],
            sources=["source"],
            tenant_ids=[_TENANT],
            event_types=["Observation"],
            raw_payloads=[
                {
                    "authz": {
                        "requested_resource": _SOURCE,
                        "tuples": [
                            {
                                "resource": _SOURCE,
                                "relation": "reader",
                                "subject": "user:reader",
                            }
                        ],
                    }
                }
            ],
            event_times=["2026-01-01T00:00:00Z"],
            entity_type="Entity",
            modality="text",
            edge_type="APPEARS_IN",
            state_type="observation",
            gol_symbol_key="domain::Entity",
            gol_event_symbol_key="domain::Observation",
            event_values=[{"source_id": _RECORD}],
        )

    await client.connect()
    try:
        async with await AsyncConnection.connect(
            admin_dsn, autocommit=True
        ) as observer:
            with (
                patch(
                    "galadril_ontology.protected_gol_effects", new=retain_permit
                ),
                patch(
                    "galadril_ontology.active_gol_source_object_id",
                    return_value=_SOURCE,
                ),
                patch(
                    "galadril_ontology.scoped_instance_id",
                    return_value=f"evt_{_RECORD}",
                ),
                patch(
                    "galadril_vision.compute.tasks.resolve_gol_reference",
                    return_value=None,
                ),
            ):
                async with asyncio.TaskGroup() as group:
                    delivery = group.create_task(deliver())
                    async with asyncio.timeout(10):
                        await writes_started.wait()
                    assert await _read_committed_rows(observer) == ([], [])
                    delivery.cancel()

                assert delivery.cancelled()
                assert await _read_committed_rows(observer) == ([], [])
                assert not permit_held

                release.set()
                assert await deliver() == [True]
                committed = await _read_committed_rows(observer)
                assert await deliver() == [True]
                assert await _read_committed_rows(observer) == committed

        event_id, same_id_on_retry, same_id_on_replay = event_ids
        assert event_id == same_id_on_retry == same_id_on_replay
        assert committed == (
            [(event_id, _TENANT)],
            [
                (
                    _TENANT,
                    _RECORD,
                    [
                        {
                            "tenant_id": _TENANT,
                            "resource": _SOURCE,
                            "relation": "reader",
                            "subject": "user:reader",
                        },
                        {
                            "tenant_id": _TENANT,
                            "resource": f"event:{_TENANT}/{event_id}",
                            "relation": "parent",
                            "subject": f"tenant:{_TENANT}",
                        },
                        {
                            "tenant_id": _TENANT,
                            "resource": f"event:{_TENANT}/{event_id}",
                            "relation": "source",
                            "subject": _SOURCE,
                        },
                    ],
                )
            ],
        )
    finally:
        await client.close()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
