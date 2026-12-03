"""Unit tests targeting the asynchronous PostgreSQL connection pool client."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import pytest
from galadril_vision.connectors.postgres.client import PostgresClient
from galadril_vision.connectors.postgres.models import Base


class FakeDSN:
    """Stub to simulate a DSN object converting to string."""

    def __str__(self) -> str:
        return "postgresql://user:pass@localhost:5432/dbname"


@pytest.mark.anyio
async def test_sqlalchemy_async_runtime_can_enter_greenlet_context() -> None:
    from sqlalchemy.util.concurrency import greenlet_spawn

    assert await greenlet_spawn(lambda: "available") == "available"


@pytest.fixture
def mock_config() -> MagicMock:
    """Provides a mocked configuration object for the Postgres connector."""
    config = MagicMock()
    config.dsn = FakeDSN()
    config.maintenance_dsn = "postgresql://user:pass@localhost:5432/dbname"
    config.min_connections = 5
    config.max_connections = 20
    config.vector_dimensions = 1024
    config.graph_name = "test_graph"
    return config


@pytest.mark.anyio
async def test_connect_waits_until_schema_initialization_finishes(
    mock_config: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered = asyncio.Event()
    release = asyncio.Event()

    class Pool:
        async def open(self) -> None:
            return None

        async def close(self) -> None:
            return None

    async def provision() -> None:
        entered.set()
        await release.wait()

    monkeypatch.setattr(
        "galadril_vision.connectors.postgres.client.AsyncConnectionPool",
        lambda **_options: Pool(),
    )
    client = PostgresClient(config=mock_config)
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
    mock_config: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered = asyncio.Event()
    calls: list[str] = []

    class Pool:
        async def open(self) -> None:
            calls.append("opened")

        async def close(self) -> None:
            calls.append("closed")

    async def provision() -> None:
        if not entered.is_set():
            entered.set()
            await asyncio.Event().wait()
        calls.append("provisioned")

    monkeypatch.setattr(
        "galadril_vision.connectors.postgres.client.AsyncConnectionPool",
        lambda **_options: Pool(),
    )
    client = PostgresClient(config=mock_config)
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
    mock_config: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    cleanup: list[str] = []

    class Pool:
        async def open(self) -> None:
            return None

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

    monkeypatch.setattr(
        "galadril_vision.connectors.postgres.client.AsyncConnectionPool",
        lambda **_options: Pool(),
    )
    monkeypatch.setattr(
        "galadril_vision.connectors.postgres.client.create_async_engine",
        lambda _dsn: MigrationEngine(),
    )
    client = PostgresClient(config=mock_config)

    with pytest.raises(RuntimeError, match="fixture provisioning failed"):
        await client.connect(initialize_database_infrastructure=True)

    assert cleanup == ["engine", "pool"]


@pytest.mark.anyio
@patch("galadril_vision.connectors.postgres.client.AsyncConnectionPool")
async def test_postgres_client_lifecycle_and_context(
    mock_pool_cls: MagicMock, mock_config: MagicMock
) -> None:
    """Validates the standard initialization, explicit connect, and connection pool shutdown."""
    mock_pool = MagicMock()
    mock_pool.open = AsyncMock()
    mock_pool.close = AsyncMock()
    mock_pool_cls.return_value = mock_pool

    client = PostgresClient(config=mock_config)

    with patch.object(
        client, "_init_database_infrastructure", new_callable=AsyncMock
    ) as mock_init:
        await client.connect(initialize_database_infrastructure=True)
        mock_init.assert_called_once()

    assert client._pool is mock_pool
    mock_pool_cls.assert_called_once_with(
        conninfo="postgresql://user:pass@localhost:5432/dbname",
        min_size=5,
        max_size=20,
        open=False,
        configure=client._configure_pooled_connection,
    )
    mock_pool.open.assert_called_once()

    await client.connect()
    assert mock_pool_cls.call_count == 1

    await client.close()
    mock_pool.close.assert_called_once()
    assert client._pool is None


@pytest.mark.anyio
@patch("galadril_vision.connectors.postgres.client.AsyncConnectionPool")
async def test_postgres_client_async_context_manager(
    mock_pool_cls: MagicMock, mock_config: MagicMock
) -> None:
    """Verifies correct behavior when wrapping the client inside an async context block."""
    mock_pool = MagicMock()
    mock_pool.open = AsyncMock()
    mock_pool.close = AsyncMock()
    mock_pool_cls.return_value = mock_pool

    with patch.object(
        PostgresClient,
        "_init_database_infrastructure",
        new_callable=AsyncMock,
    ):
        async with PostgresClient(config=mock_config) as client:
            assert client._pool is mock_pool

    mock_pool.close.assert_called_once()


@pytest.mark.anyio
async def test_configure_pooled_connection_routines() -> None:
    """Ensures sessions use preloaded AGE without privileged dynamic loading."""
    mock_cursor = AsyncMock()
    mock_cursor.execute = AsyncMock()

    mock_conn = MagicMock()
    mock_conn.cursor = MagicMock()
    mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
    mock_conn.commit = AsyncMock()

    await PostgresClient._configure_pooled_connection(mock_conn)

    mock_cursor.execute.assert_awaited_once_with(
        "SET search_path = public, ag_catalog, '$user';"
    )
    mock_conn.commit.assert_called_once()


@pytest.mark.anyio
@patch("galadril_vision.connectors.postgres.client.AsyncConnectionPool")
async def test_connect_infrastructure_failure_rollback(
    mock_pool_cls: MagicMock, mock_config: MagicMock
) -> None:
    """Verifies that failures during schema loading trigger automatic pool closure and variable resets."""
    mock_pool = MagicMock()
    mock_pool.open = AsyncMock()
    mock_pool.close = AsyncMock()
    mock_pool_cls.return_value = mock_pool

    client = PostgresClient(config=mock_config)

    with patch.object(
        client,
        "_init_database_infrastructure",
        side_effect=RuntimeError("DDL crash"),
    ):
        with pytest.raises(RuntimeError, match="DDL crash"):
            await client.connect(initialize_database_infrastructure=True)

    mock_pool.close.assert_called_once()
    assert client._pool is None


@pytest.mark.anyio
@patch("galadril_vision.connectors.postgres.client.create_async_engine")
async def test_init_database_infrastructure_flow(
    mock_create_engine: MagicMock, mock_config: MagicMock
) -> None:
    """Validates operational schema provisioning and graph creation."""
    mock_sa_conn = AsyncMock()
    mock_sa_conn.execute = AsyncMock()
    mock_sa_conn.run_sync = AsyncMock()

    empty_result = MagicMock()
    empty_result.fetchone.return_value = None
    mock_sa_conn.execute.return_value = empty_result

    mock_engine = MagicMock()
    mock_engine.begin.return_value.__aenter__.return_value = mock_sa_conn
    mock_engine.dispose = AsyncMock()
    mock_create_engine.return_value = mock_engine

    client = PostgresClient(config=mock_config)
    await client._init_database_infrastructure()

    mock_create_engine.assert_called_once_with(
        "postgresql+psycopg://user:pass@localhost:5432/dbname"
    )

    mock_sa_conn.execute.assert_any_call(ANY)
    mock_sa_conn.run_sync.assert_awaited_once_with(Base.metadata.create_all)
    mock_engine.dispose.assert_called_once()


@pytest.mark.anyio
async def test_init_rejects_noncanonical_vector_dimensions(
    mock_config: MagicMock,
) -> None:
    """Prevents runtime mappings from drifting from the migrated vector type."""
    mock_config.vector_dimensions = 128
    client = PostgresClient(config=mock_config)

    with pytest.raises(ValueError, match=r"VECTOR\(1024\)"):
        await client._init_database_infrastructure()


@pytest.mark.anyio
async def test_connection_context_delivery_success(
    mock_config: MagicMock,
) -> None:
    """Verifies that connection pools yield active connection entities correctly under normal conditions."""
    client = PostgresClient(config=mock_config)
    mock_pool = MagicMock()
    mock_conn = MagicMock()
    mock_conn.execute = AsyncMock()
    mock_conn.transaction = MagicMock()
    mock_pool.connection.return_value.__aenter__.return_value = mock_conn
    client._pool = mock_pool

    async with client.tenant_connection("tenant-test") as conn:
        assert conn is mock_conn
    mock_conn.execute.assert_awaited_once_with(
        "SELECT set_config('app.tenant_id', %s, true)",
        ("tenant-test",),
    )


@pytest.mark.anyio
async def test_connection_context_uninitialized_error(
    mock_config: MagicMock,
) -> None:
    """Ensures a RuntimeError is thrown if an acquisition is requested prior to calling connect."""
    client = PostgresClient(config=mock_config)

    with pytest.raises(RuntimeError, match="Pool not initialized"):
        async with client.tenant_connection("tenant-test"):
            pass


@pytest.fixture
def anyio_backend() -> str:
    """Runs async contracts on the production asyncio backend."""
    return "asyncio"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
