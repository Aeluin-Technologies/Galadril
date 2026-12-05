"""Unit tests targeting the asynchronous PostgreSQL connection pool client."""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager, nullcontext
from hashlib import sha256
from unittest.mock import ANY, AsyncMock, MagicMock, patch
from uuid import UUID

import pytest
from galadril_vision.common.config import PostgresConnectorConfig
from galadril_vision.connectors.postgres.client import PostgresClient
from galadril_vision.connectors.postgres.fence import (
    ExecutionFence,
    ExecutionFenceLost,
)
from galadril_vision.connectors.postgres.models import Base


class _PoolDouble:
    """Expose the awaited pool operations independently of the patched factory."""

    def __init__(self) -> None:
        self.open = AsyncMock()
        self.close = AsyncMock()
        self.connection = MagicMock()
        self.pool = MagicMock(
            open=self.open, close=self.close, connection=self.connection
        )


def _execution_fence(tenant: str) -> ExecutionFence:
    return ExecutionFence.for_command(
        tenant_id=tenant,
        pipeline_identity=f"{tenant}/pipeline/revision-00000000001",
        publication_revision="revision-00000000001",
        step="persist",
        command_id=UUID(int=1),
        attempt=2,
        lease_token=UUID("d50d1519-0266-4f40-8ee8-e76d56eb913d"),
        admission="fixture-admission",
    )


@pytest.mark.anyio
@pytest.mark.parametrize("authorized", [True, False, None])
async def test_sink_scope_checks_current_fence_in_the_write_transaction(
    postgres_config: PostgresConnectorConfig,
    monkeypatch: pytest.MonkeyPatch,
    authorized: bool | None,
) -> None:
    events: list[str] = []

    @asynccontextmanager
    async def transaction() -> AsyncGenerator[None]:
        events.append("begin")
        try:
            yield
        finally:
            events.append("end")

    async def execute(statement: str, values: tuple[object, ...]) -> MagicMock:
        if "set_config" in statement:
            assert values == ("tenant-test",)
            events.append("tenant")
            return MagicMock()

        assert "public.vision_begin_sink_effect" in statement
        assert values == (
            "vision/1/tenant-test/pipeline/revision-00000000001/"
            "00000000-0000-0000-0000-000000000001/persist",
            UUID("d50d1519-0266-4f40-8ee8-e76d56eb913d"),
            "tenant-test",
            "revision-00000000001",
            2,
            sha256(b"fixture-admission").digest(),
        )
        events.append("fence")
        return MagicMock(
            fetchone=AsyncMock(
                return_value=None if authorized is None else (authorized,)
            )
        )

    connection = MagicMock(execute=execute, transaction=transaction)
    pool = _PoolDouble()
    pool.connection.return_value = nullcontext(connection)
    monkeypatch.setattr(
        "galadril_vision.connectors.postgres.client.AsyncConnectionPool",
        MagicMock(return_value=pool.pool),
    )
    client = PostgresClient(postgres_config)
    await client.connect()

    fence = _execution_fence("tenant-test")
    if authorized:
        async with client.tenant_connection(
            "tenant-test", execution_fence=fence
        ) as writer:
            assert writer is connection
            events.append("write")

        assert events == ["begin", "tenant", "fence", "write", "end"]
    else:
        with pytest.raises(ExecutionFenceLost, match="execution lease"):
            async with client.tenant_connection(
                "tenant-test", execution_fence=fence
            ):
                events.append("write")

        assert events == ["begin", "tenant", "fence", "end"]


@pytest.mark.anyio
async def test_cross_tenant_fence_prevents_opening_a_pool_connection(
    postgres_config: PostgresConnectorConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool = _PoolDouble()
    monkeypatch.setattr(
        "galadril_vision.connectors.postgres.client.AsyncConnectionPool",
        MagicMock(return_value=pool.pool),
    )
    client = PostgresClient(postgres_config)
    await client.connect()

    with pytest.raises(ExecutionFenceLost, match="execution lease"):
        async with client.tenant_connection(
            "tenant-test", execution_fence=_execution_fence("tenant-other")
        ):
            pytest.fail("cross-tenant scope opened")

    pool.connection.assert_not_called()


async def _assert_no_published_pool(client: PostgresClient) -> None:
    with pytest.raises(RuntimeError, match="Pool not initialized"):
        async with client.tenant_connection("tenant-test"):
            pass


@pytest.mark.anyio
async def test_sqlalchemy_async_runtime_can_enter_greenlet_context() -> None:
    from sqlalchemy.util.concurrency import greenlet_spawn

    assert await greenlet_spawn(lambda: "available") == "available"


@pytest.fixture
def postgres_config() -> PostgresConnectorConfig:
    """Use production connection settings with a fixed test DSN."""
    return PostgresConnectorConfig(
        database="dbname",
        host="localhost:5432",
        user="user",
        password="pass",
        graph_name="test_graph",
    )


@pytest.mark.anyio
async def test_connect_waits_until_schema_initialization_finishes(
    postgres_config: PostgresConnectorConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered = asyncio.Event()
    release = asyncio.Event()

    class Pool:
        async def open(self, *, wait: bool) -> None:
            assert wait

        async def close(self) -> None:
            return None

    async def provision() -> None:
        entered.set()
        await release.wait()

    def create_pool(**_options: object) -> Pool:
        return Pool()

    monkeypatch.setattr(
        "galadril_vision.connectors.postgres.client.AsyncConnectionPool",
        create_pool,
    )
    client = PostgresClient(config=postgres_config)
    monkeypatch.setattr(client, "_init_database_infrastructure", provision)

    async with asyncio.timeout(5), asyncio.TaskGroup() as connections:
        connections.create_task(
            client.connect(initialize_database_infrastructure=True)
        )
        await entered.wait()
        waiter = connections.create_task(client.connect())
        await asyncio.sleep(0)

        assert not waiter.done()
        release.set()

    await client.close()


@pytest.mark.anyio
async def test_cancelled_schema_initialization_closes_unpublished_pool(
    postgres_config: PostgresConnectorConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered = asyncio.Event()
    calls: list[str] = []

    class Pool:
        async def open(self, *, wait: bool) -> None:
            assert wait
            calls.append("opened")

        async def close(self) -> None:
            calls.append("closed")

    async def provision() -> None:
        if not entered.is_set():
            entered.set()
            await asyncio.Event().wait()
        calls.append("provisioned")

    def create_pool(**_options: object) -> Pool:
        return Pool()

    monkeypatch.setattr(
        "galadril_vision.connectors.postgres.client.AsyncConnectionPool",
        create_pool,
    )
    client = PostgresClient(config=postgres_config)
    monkeypatch.setattr(client, "_init_database_infrastructure", provision)

    async with asyncio.timeout(5):
        connection = asyncio.create_task(
            client.connect(initialize_database_infrastructure=True)
        )
        await entered.wait()
        connection.cancel()
        with pytest.raises(asyncio.CancelledError):
            await connection

        await client.connect(initialize_database_infrastructure=True)
        await client.close()

    assert calls == ["opened", "closed", "opened", "provisioned", "closed"]


@pytest.mark.anyio
async def test_failed_provisioning_disposes_its_engine_and_pool(
    postgres_config: PostgresConnectorConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    cleanup: list[str] = []

    class Pool:
        async def open(self, *, wait: bool) -> None:
            assert wait

        async def close(self) -> None:
            cleanup.append("pool")

    class Connection:
        async def execute(self, _statement: object) -> None:
            raise RuntimeError("fixture provisioning failed")

    class MigrationEngine:
        @asynccontextmanager
        async def begin(self) -> AsyncGenerator[Connection]:
            yield Connection()

        async def dispose(self) -> None:
            cleanup.append("engine")

    def create_pool(**_options: object) -> Pool:
        return Pool()

    monkeypatch.setattr(
        "galadril_vision.connectors.postgres.client.AsyncConnectionPool",
        create_pool,
    )

    def create_engine(_dsn: str) -> MigrationEngine:
        return MigrationEngine()

    monkeypatch.setattr(
        "galadril_vision.connectors.postgres.client.create_async_engine",
        create_engine,
    )
    client = PostgresClient(config=postgres_config)

    with pytest.raises(RuntimeError, match="fixture provisioning failed"):
        await client.connect(initialize_database_infrastructure=True)

    assert cleanup == ["engine", "pool"]


@pytest.mark.anyio
@patch("galadril_vision.connectors.postgres.client.AsyncConnectionPool")
async def test_postgres_client_lifecycle_and_context(
    mock_pool_cls: MagicMock, postgres_config: PostgresConnectorConfig
) -> None:
    """Validates the standard initialization, explicit connect, and connection pool shutdown."""
    pool = _PoolDouble()
    mock_pool_cls.return_value = pool.pool

    client = PostgresClient(config=postgres_config)

    with patch.object(
        client, "_init_database_infrastructure", new_callable=AsyncMock
    ) as mock_init:
        await client.connect(initialize_database_infrastructure=True)
        mock_init.assert_awaited_once()
    mock_pool_cls.assert_called_once_with(
        conninfo="postgresql://user:pass@localhost:5432/dbname",
        min_size=5,
        max_size=20,
        open=False,
        configure=ANY,
    )
    pool.open.assert_awaited_once_with(wait=True)

    await client.connect()
    assert mock_pool_cls.call_count == 1

    await client.close()
    pool.close.assert_awaited_once()
    await _assert_no_published_pool(client)


@pytest.mark.anyio
@patch("galadril_vision.connectors.postgres.client.AsyncConnectionPool")
async def test_postgres_client_async_context_manager(
    mock_pool_cls: MagicMock, postgres_config: PostgresConnectorConfig
) -> None:
    """Verifies correct behavior when wrapping the client inside an async context block."""
    pool = _PoolDouble()
    mock_pool_cls.return_value = pool.pool

    with patch.object(
        PostgresClient,
        "_init_database_infrastructure",
        new_callable=AsyncMock,
    ):
        async with PostgresClient(config=postgres_config):
            pool.open.assert_awaited_once_with(wait=True)
            pool.close.assert_not_awaited()

    pool.close.assert_awaited_once()


@pytest.mark.anyio
async def test_configure_pooled_connection_routines(
    postgres_config: PostgresConnectorConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ensures sessions use preloaded AGE without privileged dynamic loading."""
    execute = AsyncMock()
    fetchone = AsyncMock(return_value=(False, False, "search_path"))
    commit = AsyncMock()
    connection = MagicMock(
        cursor=MagicMock(
            return_value=nullcontext(
                MagicMock(execute=execute, fetchone=fetchone)
            )
        ),
        commit=commit,
    )

    def create_pool(
        *,
        configure: Callable[[MagicMock], Awaitable[None]],
        **_options: object,
    ) -> MagicMock:
        async def open_pool(*, wait: bool) -> None:
            assert wait
            await configure(connection)

        return MagicMock(open=open_pool, close=AsyncMock())

    monkeypatch.setattr(
        "galadril_vision.connectors.postgres.client.AsyncConnectionPool",
        create_pool,
    )
    client = PostgresClient(config=postgres_config)
    await client.connect()
    await client.close()

    execute.assert_awaited_once()
    fetchone.assert_awaited_once()
    commit.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "role",
    [(True, False, ""), (False, True, ""), None],
    ids=["superuser", "bypass_rls", "missing"],
)
async def test_application_pool_rejects_an_unverified_role(
    postgres_config: PostgresConnectorConfig,
    monkeypatch: pytest.MonkeyPatch,
    role: tuple[bool, bool, str] | None,
) -> None:
    """Reject role configurations that PostgreSQL cannot use to enforce RLS."""
    fetchone = AsyncMock(return_value=role)
    commit = AsyncMock()
    execute = AsyncMock()
    connection = MagicMock(
        cursor=MagicMock(
            return_value=nullcontext(
                MagicMock(execute=execute, fetchone=fetchone)
            )
        ),
        commit=commit,
    )
    close = AsyncMock()

    def create_pool(
        *,
        configure: Callable[[MagicMock], Awaitable[None]],
        **_options: object,
    ) -> MagicMock:
        async def open_pool(*, wait: bool = False) -> None:
            if wait:
                await configure(connection)

        return MagicMock(open=open_pool, close=close)

    monkeypatch.setattr(
        "galadril_vision.connectors.postgres.client.AsyncConnectionPool",
        create_pool,
    )
    client = PostgresClient(config=postgres_config)
    provision = AsyncMock()
    monkeypatch.setattr(client, "_init_database_infrastructure", provision)

    with pytest.raises(RuntimeError, match="cannot enforce tenant RLS"):
        await client.connect(initialize_database_infrastructure=True)

    execute.assert_awaited_once()
    fetchone.assert_awaited_once()
    commit.assert_not_awaited()
    provision.assert_not_awaited()
    close.assert_awaited_once()
    await _assert_no_published_pool(client)


@pytest.mark.anyio
@patch("galadril_vision.connectors.postgres.client.AsyncConnectionPool")
async def test_empty_pool_validates_its_first_physical_connection(
    mock_pool_cls: MagicMock, postgres_config: PostgresConnectorConfig
) -> None:
    postgres_config.min_connections = 0
    pool = _PoolDouble()
    pool.connection.return_value = nullcontext()
    mock_pool_cls.return_value = pool.pool
    client = PostgresClient(config=postgres_config)

    await client.connect()

    pool.open.assert_awaited_once_with(wait=True)
    pool.connection.assert_called_once_with()
    await client.close()


@pytest.mark.anyio
@pytest.mark.parametrize("separate_identity", [False, True])
async def test_maintenance_configures_only_its_declared_role(
    postgres_config: PostgresConnectorConfig,
    monkeypatch: pytest.MonkeyPatch,
    separate_identity: bool,
) -> None:
    """Keep the outbox role separate from the tenant application guard."""
    if separate_identity:
        postgres_config.maintenance_user = "maintenance_fixture"
        postgres_config.maintenance_password = "fixture_password"

    execute = AsyncMock()
    fetchone = AsyncMock(return_value=(False, False, "search_path"))
    commit = AsyncMock()
    connection = MagicMock(
        cursor=MagicMock(
            return_value=nullcontext(
                MagicMock(execute=execute, fetchone=fetchone)
            )
        ),
        commit=commit,
    )
    dsn_values: list[str] = []

    def create_pool(
        *,
        conninfo: str,
        configure: Callable[[MagicMock], Awaitable[None]],
        **_options: object,
    ) -> MagicMock:
        dsn_values.append(conninfo)

        async def open_pool(**_options: object) -> None:
            await configure(connection)

        return MagicMock(
            open=open_pool,
            close=AsyncMock(),
            connection=MagicMock(return_value=nullcontext(connection)),
        )

    monkeypatch.setattr(
        "galadril_vision.connectors.postgres.client.AsyncConnectionPool",
        create_pool,
    )
    async with PostgresClient(config=postgres_config) as client:
        async with client.maintenance_connection():
            pass

    expected_maintenance_dsn = (
        postgres_config.maintenance_dsn
        if separate_identity
        else postgres_config.dsn
    )
    assert dsn_values == [postgres_config.dsn, expected_maintenance_dsn]
    assert execute.await_count == commit.await_count == 2
    assert fetchone.await_count == (1 if separate_identity else 2)


@pytest.mark.anyio
@patch("galadril_vision.connectors.postgres.client.AsyncConnectionPool")
async def test_connect_infrastructure_failure_rollback(
    mock_pool_cls: MagicMock, postgres_config: PostgresConnectorConfig
) -> None:
    """Verifies that failures during schema loading trigger automatic pool closure and variable resets."""
    pool = _PoolDouble()
    mock_pool_cls.return_value = pool.pool

    client = PostgresClient(config=postgres_config)

    with patch.object(
        client,
        "_init_database_infrastructure",
        side_effect=RuntimeError("DDL crash"),
    ):
        with pytest.raises(RuntimeError, match="DDL crash"):
            await client.connect(initialize_database_infrastructure=True)

    pool.close.assert_awaited_once()
    await _assert_no_published_pool(client)


@pytest.mark.anyio
@patch("galadril_vision.connectors.postgres.client.create_async_engine")
@patch("galadril_vision.connectors.postgres.client.AsyncConnectionPool")
async def test_init_database_infrastructure_flow(
    mock_pool_cls: MagicMock,
    mock_create_engine: MagicMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Validates operational schema provisioning and graph creation."""
    empty_result = MagicMock(fetchone=MagicMock(return_value=None))
    execute = AsyncMock(return_value=empty_result)
    run_sync = AsyncMock()
    connection = MagicMock(execute=execute, run_sync=run_sync)
    dispose = AsyncMock()
    mock_create_engine.return_value = MagicMock(
        begin=MagicMock(return_value=nullcontext(connection)), dispose=dispose
    )
    mock_pool_cls.return_value = _PoolDouble().pool

    client = PostgresClient(config=postgres_config)
    await client.connect(initialize_database_infrastructure=True)
    await client.close()

    mock_create_engine.assert_called_once_with(
        "postgresql+psycopg://user:pass@localhost:5432/dbname"
    )
    execute.assert_any_await(ANY)
    run_sync.assert_awaited_once_with(Base.metadata.create_all)
    dispose.assert_awaited_once()


@pytest.mark.anyio
@patch("galadril_vision.connectors.postgres.client.AsyncConnectionPool")
async def test_init_rejects_noncanonical_vector_dimensions(
    mock_pool_cls: MagicMock, postgres_config: PostgresConnectorConfig
) -> None:
    """Prevents runtime mappings from drifting from the migrated vector type."""
    mock_pool_cls.return_value = _PoolDouble().pool
    postgres_config.vector_dimensions = 128
    client = PostgresClient(config=postgres_config)

    with pytest.raises(ValueError, match=r"VECTOR\(1024\)"):
        await client.connect(initialize_database_infrastructure=True)


@pytest.mark.anyio
@patch("galadril_vision.connectors.postgres.client.AsyncConnectionPool")
async def test_connection_context_delivery_success(
    mock_pool_cls: MagicMock, postgres_config: PostgresConnectorConfig
) -> None:
    """Verifies that a public lease sets the tenant before yielding the connection."""
    execute = AsyncMock()
    connection = MagicMock(
        execute=execute, transaction=MagicMock(return_value=nullcontext())
    )
    pool = _PoolDouble()
    pool.connection.return_value = nullcontext(connection)
    mock_pool_cls.return_value = pool.pool
    client = PostgresClient(config=postgres_config)
    await client.connect()

    async with client.tenant_connection("tenant-test") as conn:
        assert conn is connection
        execute.assert_awaited_once_with(
            "SELECT set_config('app.tenant_id', %s, true)",
            ("tenant-test",),
        )

    await client.close()


@pytest.mark.anyio
async def test_connection_context_uninitialized_error(
    postgres_config: PostgresConnectorConfig,
) -> None:
    """Ensures a RuntimeError is thrown if an acquisition is requested prior to calling connect."""
    client = PostgresClient(config=postgres_config)

    await _assert_no_published_pool(client)


@pytest.fixture
def anyio_backend() -> str:
    """Runs async contracts on the production asyncio backend."""
    return "asyncio"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
