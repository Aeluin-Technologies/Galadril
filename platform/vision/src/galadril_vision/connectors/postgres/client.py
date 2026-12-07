"""PostgreSQL async connection pool client."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from psycopg import AsyncConnection
from psycopg.errors import LockNotAvailable, TransactionTimeout
from psycopg.rows import TupleRow
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection as MigrationConnection
from sqlalchemy.ext.asyncio import create_async_engine
from structlog.stdlib import get_logger

from galadril_vision.common.types import normalize_tenant_id
from galadril_vision.connectors.postgres.fence import ExecutionFenceLost
from galadril_vision.connectors.postgres.models import EMBEDDING_DIM, Base
from galadril_vision.connectors.postgres.schema import vision_schema_sql

if TYPE_CHECKING:
    from galadril_vision.common.config import PostgresConnectorConfig
    from galadril_vision.connectors.postgres.fence import ExecutionFence

logger = get_logger(__name__)


async def limit_effect_transaction(
    conn: AsyncConnection[TupleRow], deadline: float
) -> None:
    """Apply the remaining monotonic time budget to a fenced transaction.

    Raises:
        TimeoutError: The retained effect budget has already expired.
        RuntimeError: PostgreSQL cannot bound both the lock and transaction.
    """
    remaining_ms = int((deadline - asyncio.get_running_loop().time()) * 1000)
    if remaining_ms <= 0:
        raise TimeoutError("Sink effect deadline exceeded")

    limits = await conn.execute(
        """
        SELECT pg_catalog.set_config(
            name, LEAST(%s, NULLIF(setting::integer, 0))::text, true
        )
        FROM pg_catalog.pg_settings
        WHERE name IN ('lock_timeout', 'transaction_timeout')
        """,
        (remaining_ms,),
    )
    if limits.rowcount != 2:
        raise RuntimeError("PostgreSQL transaction timeout is unavailable")


class PostgresClient:
    """Manages an asynchronous connection pool to PostgreSQL."""

    def __init__(self, config: PostgresConnectorConfig) -> None:
        """Initializes the client.

        Args:
            config: Database connection and configuration settings.
        """
        self._config = config
        self._pool: AsyncConnectionPool[AsyncConnection[TupleRow]] | None = None
        self._maintenance_pool: (
            AsyncConnectionPool[AsyncConnection[TupleRow]] | None
        ) = None
        self._connect_lock = asyncio.Lock()
        self._maintenance_lock = asyncio.Lock()

    @staticmethod
    async def _configure_pooled_connection(
        conn: AsyncConnection[TupleRow],
    ) -> None:
        """Admit an RLS subject and initialize its AGE search path."""
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT rolsuper, rolbypassrls,
                       pg_catalog.set_config(
                           'search_path', 'public, ag_catalog, "$user"', false
                       )
                FROM pg_catalog.pg_roles
                WHERE rolname = current_user
                """
            )
            role: tuple[object, ...] | None = await cur.fetchone()
            if role is None or role[:2] != (False, False):
                raise RuntimeError(
                    "PostgreSQL application role cannot enforce tenant RLS"
                )
        await conn.commit()

    @staticmethod
    async def _configure_maintenance_connection(
        conn: AsyncConnection[TupleRow],
    ) -> None:
        """Initialize the search path for the separate outbox identity."""
        async with conn.cursor() as cur:
            await cur.execute("SET search_path = public, ag_catalog, '$user';")
        await conn.commit()

    async def connect(
        self, *, initialize_database_infrastructure: bool = False
    ) -> None:
        """Publish the pool once at least one configured connection is ready.

        Concurrent connect callers observe the same fully initialized pool.
        Cancellation before publication releases the provisional pool.

        Args:
            initialize_database_infrastructure: True to provision the current
                schema and extensions. Defaults to False.

        Raises:
            Exception: If pool initialization or database provisioning fails.
        """
        if self._pool is not None:
            return

        async with self._connect_lock:
            if self._pool is not None:
                return

            pool: AsyncConnectionPool[AsyncConnection[TupleRow]] = (
                AsyncConnectionPool(
                    conninfo=str(self._config.dsn),
                    min_size=self._config.min_connections,
                    max_size=self._config.max_connections,
                    open=False,
                    configure=self._configure_pooled_connection,
                )
            )
            try:
                await pool.open(wait=True)
                if self._config.min_connections == 0:
                    async with pool.connection():
                        pass
                if initialize_database_infrastructure:
                    await self._init_database_infrastructure()
            except BaseException:
                try:
                    await pool.close()
                except Exception as error:
                    logger.warning(
                        "postgres_provisional_pool_cleanup_failed",
                        error_type=type(error).__name__,
                    )
                raise

            self._pool = pool
            logger.info(
                "postgres_pool_initialized",
                min_size=self._config.min_connections,
                max_size=self._config.max_connections,
            )

    async def _init_database_infrastructure(self) -> None:
        """Creates operational tables and applies Vision-owned SQL resources.

        Raises:
            ValueError: If runtime vector dimensions differ from the migrated
                schema.
        """
        sa_dsn = str(self._config.dsn).replace(
            "postgresql://", "postgresql+psycopg://"
        )

        if int(self._config.vector_dimensions) != EMBEDDING_DIM:
            raise ValueError(
                "Vision vector dimensions must match the migrated "
                f"VECTOR({EMBEDDING_DIM}) schema"
            )

        graph = self._config.graph_name
        engine = create_async_engine(sa_dsn)
        provisioned = False
        try:
            async with engine.begin() as connection:
                await _provision_schema(connection, graph)
            provisioned = True
        finally:
            try:
                await engine.dispose()
            except Exception as error:
                if provisioned:
                    raise
                logger.warning(
                    "postgres_migration_engine_cleanup_failed",
                    error_type=type(error).__name__,
                )

        logger.info("postgres_operational_schema_initialized", graph=graph)

    @asynccontextmanager
    async def tenant_connection(
        self,
        tenant_id: str,
        *,
        execution_fence: ExecutionFence | None = None,
        effect_deadline: float | None = None,
    ) -> AsyncGenerator[AsyncConnection[TupleRow]]:
        """Yield a tenant transaction with the optional native execution fence.

        An effect deadline uses the owning event loop's monotonic clock.
        PostgreSQL retains any stricter transaction or lock timeout.

        Raises:
            RuntimeError: If the connection pool has not been initialized.
            ExecutionFenceLost: If the native claim no longer owns writes.
            TimeoutError: If the effect deadline or bounded lock wait expires.
        """
        if self._pool is None:
            raise RuntimeError("Pool not initialized. Call connect() first.")

        tenant_id_val = normalize_tenant_id(tenant_id)
        if execution_fence is not None and (
            execution_fence.tenant_id != tenant_id_val
        ):
            raise ExecutionFenceLost()

        try:
            async with self._pool.connection() as conn, conn.transaction():
                if effect_deadline is not None:
                    await limit_effect_transaction(conn, effect_deadline)
                await conn.execute(
                    "SELECT set_config('app.tenant_id', %s, true)",
                    (tenant_id_val,),
                )
                if execution_fence is not None:
                    await execution_fence.lock(conn)
                yield conn
        except (LockNotAvailable, TransactionTimeout) as error:
            if effect_deadline is None:
                raise
            raise TimeoutError("Sink effect deadline exceeded") from error

    @asynccontextmanager
    async def maintenance_connection(
        self,
    ) -> AsyncGenerator[AsyncConnection[TupleRow]]:
        """Yields an unscoped connection using a constrained non-superuser role.

        The optional maintenance identity may bypass RLS only for explicitly
        granted background-work tables. Falling back to the application identity
        preserves fail-closed behavior when no maintenance identity is configured.
        """
        if self._pool is None:
            raise RuntimeError("Pool not initialized. Call connect() first.")
        maintenance_dsn = self._config.maintenance_dsn
        if maintenance_dsn:
            connection_dsn = maintenance_dsn
            configure = self._configure_maintenance_connection
        else:
            connection_dsn = str(self._config.dsn)
            configure = self._configure_pooled_connection
        async with self._maintenance_lock:
            pool: AsyncConnectionPool[AsyncConnection[TupleRow]] | None = (
                self._maintenance_pool
            )
            if pool is None:
                pool = AsyncConnectionPool(
                    conninfo=connection_dsn,
                    min_size=1,
                    max_size=2,
                    open=False,
                    configure=configure,
                )
                await pool.open()
                self._maintenance_pool = pool

        async with pool.connection() as conn:
            yield conn

    async def close(self) -> None:
        """Closes the connection pool."""
        async with self._connect_lock:
            if self._pool:
                await self._pool.close()
                self._pool = None
            if self._maintenance_pool:
                await self._maintenance_pool.close()
                self._maintenance_pool = None
            logger.info("postgres_pool_closed")

    async def __aenter__(self) -> PostgresClient:
        await self.connect()
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.close()


async def _provision_schema(
    connection: MigrationConnection, graph: str
) -> None:
    """Apply Vision's schema in the migration owner's open transaction."""
    statements = iter(vision_schema_sql())
    extensions = next(statements, None)
    if extensions is None:
        raise RuntimeError("Vision PostgreSQL resources are unavailable")

    await connection.execute(text(extensions))
    await connection.execute(
        text("SET search_path = public, ag_catalog, '$user';")
    )

    existing = await connection.execute(
        text("SELECT 1 FROM ag_catalog.ag_graph WHERE name = :name_str"),
        {"name_str": graph},
    )
    if not existing.fetchone():
        await connection.execute(
            text("SELECT * FROM ag_catalog.create_graph(:name)"),
            {"name": graph},
        )

    await connection.run_sync(Base.metadata.create_all)
    for statement in statements:
        await connection.execute(text(statement))
