"""Verify concurrent, tenant-scoped LI-ESKG ownership in PostgreSQL."""

from __future__ import annotations

from collections.abc import Iterator
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from psycopg import AsyncConnection
from psycopg.rows import TupleRow
from testcontainers.community.postgres import PostgresContainer

_REVISIONS = ("a" * 32, "b" * 32)
_ADMISSION = sha256(b"fixture-admission").digest()
_PAYLOAD = sha256(b"fixture-payload").digest()
_OUTPUT = '{"data":[{"resolution_probability":1.0}]}'
type ClaimCoordinates = tuple[str, UUID, str, str, int, bytes]


@pytest.fixture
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


async def _seed(
    connection: AsyncConnection[TupleRow], tenant: str, revision: str
) -> ClaimCoordinates:
    command_id = uuid4()
    token = uuid4()
    pipeline = f"{tenant}/profile/{revision}"
    key = f"vision/1/{pipeline}/{command_id}/resolve"
    await connection.execute(
        """
        INSERT INTO public.pipeline_executions (
            idempotency_key, command_id, correlation_id, tenant_id, pipeline,
            step, status, attempt, lease_expires_at, publication_revision,
            lease_token, sink_admission_sha256, sink_payload_sha256
        ) VALUES (%s, %s, %s, %s, %s, 'resolve', 'running', 0,
                  now() + interval '1 minute', %s, %s, %s, %s)
        """,
        (
            key,
            str(command_id),
            str(command_id),
            tenant,
            pipeline,
            revision,
            token,
            _ADMISSION,
            _PAYLOAD,
        ),
    )
    return key, token, tenant, revision, 0, _ADMISSION


async def _apply_schema(connection: AsyncConnection[TupleRow]) -> None:
    await connection.execute(
        """
        DO $role$ BEGIN
            CREATE ROLE galadril_app NOLOGIN;
        EXCEPTION WHEN duplicate_object THEN
            NULL;
        END $role$;
        """
    )
    resource_root = (
        Path(__file__).parents[2]
        / "src"
        / "galadril_vision"
        / "connectors"
        / "postgres"
        / "sql"
    )
    ledger = resource_root.joinpath("005_execution_lease_fence.sql")
    await connection.execute(ledger.read_text(encoding="utf-8"))
    ownership = resource_root.joinpath("007_identity_runtime_fence.sql")
    await connection.execute(ownership.read_text(encoding="utf-8"))


async def _bind(connection: AsyncConnection[TupleRow], tenant: str) -> None:
    await connection.execute("SET LOCAL ROLE galadril_app")
    await connection.execute(
        "SELECT set_config('app.tenant_id', %s, true)", (tenant,)
    )


async def _enter(
    connection: AsyncConnection[TupleRow], coordinates: ClaimCoordinates
) -> bool:
    cursor = await connection.execute(
        "SELECT public.vision_enter_identity_work(%s,%s,%s,%s,%s,%s)",
        coordinates,
    )
    return await cursor.fetchone() == (True,)


async def _finish(
    connection: AsyncConnection[TupleRow], coordinates: ClaimCoordinates
) -> bool:
    cursor = await connection.execute(
        "SELECT public.vision_finish_identity_work(%s,%s,%s,%s,%s,%s,%s)",
        (*coordinates, _OUTPUT),
    )
    return await cursor.fetchone() == (True,)


@pytest.mark.anyio
async def test_identity_owner_excludes_same_tenant_across_revisions(
    postgres_dsn: str,
) -> None:
    """A competing revision must wait for the real owner to leave."""
    async with (
        await AsyncConnection.connect(postgres_dsn) as admin,
        await AsyncConnection.connect(postgres_dsn) as owner,
        await AsyncConnection.connect(postgres_dsn) as contender,
    ):
        await _apply_schema(admin)
        first = await _seed(admin, "tenant-a", _REVISIONS[0])
        next_revision = await _seed(admin, "tenant-a", _REVISIONS[1])
        another_tenant = await _seed(admin, "tenant-b", _REVISIONS[0])
        await admin.commit()

        async with owner.transaction():
            await _bind(owner, "tenant-a")
            assert await _enter(owner, first)

            async with contender.transaction():
                await _bind(contender, "tenant-a")
                assert not await _enter(contender, next_revision)

            async with contender.transaction():
                await _bind(contender, "tenant-b")
                assert await _enter(contender, another_tenant)

        async with contender.transaction():
            await _bind(contender, "tenant-a")
            assert await _enter(contender, next_revision)


@pytest.mark.anyio
async def test_identity_result_is_visible_only_after_fenced_commit(
    postgres_dsn: str,
) -> None:
    """A stale claim cannot commit or read another owner's result."""
    async with (
        await AsyncConnection.connect(postgres_dsn) as admin,
        await AsyncConnection.connect(postgres_dsn) as owner,
    ):
        await _apply_schema(admin)
        coordinates = await _seed(admin, "tenant-a", _REVISIONS[0])
        await admin.commit()

        await _bind(owner, "tenant-a")
        assert await _enter(owner, coordinates)
        assert await _finish(owner, coordinates)
        await owner.rollback()

        key, token, tenant, revision, attempt, admission = coordinates
        async with owner.transaction():
            await _bind(owner, "tenant-a")
            assert not await _finish(owner, coordinates)
            assert not await _enter(
                owner, (key, uuid4(), tenant, revision, attempt, admission)
            )
            assert not await _enter(
                owner, (key, token, tenant, revision, attempt, _PAYLOAD)
            )
            assert await _enter(owner, coordinates)
            assert await _finish(owner, coordinates)

        async with owner.transaction():
            await _bind(owner, "tenant-b")
            assert not await _enter(owner, coordinates)
            cursor = await owner.execute(
                "SELECT output_wire FROM public.identity_execution_outcomes"
            )
            assert await cursor.fetchall() == []

        cursor = await admin.execute(
            "SELECT output_wire FROM public.identity_execution_outcomes"
        )
        assert await cursor.fetchall() == [(_OUTPUT,)]


@pytest.mark.anyio
async def test_reclaimed_command_cannot_write_until_old_worker_leaves(
    postgres_dsn: str,
) -> None:
    """An old SQL session holds ownership while its current claim is fenced."""
    async with (
        await AsyncConnection.connect(postgres_dsn) as admin,
        await AsyncConnection.connect(postgres_dsn) as owner,
        await AsyncConnection.connect(postgres_dsn) as replacement,
    ):
        await _apply_schema(admin)
        previous = await _seed(admin, "tenant-a", _REVISIONS[0])
        await admin.commit()

        await _bind(owner, "tenant-a")
        assert await _enter(owner, previous)

        # As in a Rust controller restart, ownership of the execution row can
        # advance without waiting for a worker that's still inside the solver.
        key, _, tenant, revision, attempt, admission = previous
        next_token = uuid4()
        await admin.execute(
            "UPDATE public.pipeline_executions SET lease_token = %s "
            "WHERE idempotency_key = %s",
            (next_token, key),
        )
        await admin.commit()
        current = (key, next_token, tenant, revision, attempt, admission)

        async with replacement.transaction():
            await _bind(replacement, "tenant-a")
            assert not await _enter(replacement, current)

        assert not await _finish(owner, previous)
        await owner.close()

        async with replacement.transaction():
            await _bind(replacement, "tenant-a")
            assert await _enter(replacement, current)
            assert await _finish(replacement, current)

        cursor = await admin.execute(
            "SELECT output_wire FROM public.identity_execution_outcomes"
        )
        assert await cursor.fetchall() == [(_OUTPUT,)]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
