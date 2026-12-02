"""Unit tests targeting vector storage mappings, dimensionality filters, and similarity calculations."""

from __future__ import annotations


from collections.abc import AsyncGenerator, Iterator, Sequence
from contextlib import asynccontextmanager, nullcontext
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from galadril_ontology import GolDenied, GolEffect
from galadril_vision.common.config import PostgresConnectorConfig
from galadril_vision.common.exceptions import VectorSearchError
from galadril_vision.common.types import EntityEmbedding
from galadril_vision.connectors.postgres.client import PostgresClient
from galadril_vision.connectors.postgres.vector import (
    CandidateSnapshot,
    VectorStore,
)
from galadril_vision.identity.contracts import ResolutionDecision
from psycopg import AsyncConnection
from psycopg.rows import TupleRow
from pydantic import JsonValue


@pytest.mark.anyio
async def test_prototype_insert_matches_the_signed_embedding_snapshot(
    mock_postgres_client: _ClientMock, postgres_config: PostgresConnectorConfig
) -> None:
    """Caller mutation during authorization cannot change the persisted vector."""
    embedding = [1.0, 0.0, 0.0, 0.0]
    writes: list[tuple[object, ...]] = []

    async def execute(
        _statement: str, parameters: tuple[object, ...]
    ) -> SimpleNamespace:
        writes.append(parameters)
        return SimpleNamespace(fetchone=AsyncMock(return_value=("entity-a",)))

    conn = MagicMock(execute=execute, _vector_registered=True)
    decision = ResolutionDecision(
        entity_id="entity-a",
        action="create",
        licorne_identity_id=41,
        observation_id=1,
        decision_id=2,
        inference_id=3,
        probabilities=(),
        selected_probability=None,
        created_identity=True,
        final_version=None,
        h3_cell=None,
        iterations=0,
        residual=0.0,
        exact=True,
    )

    @asynccontextmanager
    async def authorize(
        *, proposal: dict[str, JsonValue], **_kwargs: object
    ) -> AsyncGenerator[str]:
        assert proposal["embedding"] == [1.0, 0.0, 0.0, 0.0]
        embedding[0] = 0.5
        yield "signed-receipt"

    with patch(
        "galadril_vision.connectors.postgres.vector.protected_gol_state_effect",
        new=authorize,
    ):
        await VectorStore(
            mock_postgres_client.client, postgres_config
        ).store_identity_prototype_on_connection(
            conn,
            tenant_id="tenant-a",
            modality="text",
            embedding=embedding,
            decision=decision,
            observation_key="observation-a",
        )

    (parameters,) = writes
    assert parameters[4] == [1.0, 0.0, 0.0, 0.0]
    assert parameters[7] == "signed-receipt"


@pytest.mark.anyio
@pytest.mark.parametrize("scale", [1.0, 1e-300, 1e300])
async def test_candidate_ranking_follows_receipt_authorization(
    mock_postgres_client: _ClientMock,
    postgres_config: PostgresConnectorConfig,
    scale: float,
) -> None:
    """An unreadable prototype must never affect nearest-neighbor ordering."""
    store = VectorStore(mock_postgres_client.client, postgres_config)
    value = {
        "entity_id": "entity-a",
        "licorne_identity_id": "41",
        "modality": "text",
        "embedding": [scale, 0.0, 0.0, 0.0],
        "observation_key": "observation-a",
    }
    connection, _ = _connection_mock(
        [("entity-a", value, "signed-receipt", "revision-a")]
    )
    held = False

    @asynccontextmanager
    async def authorized(
        effects: tuple[GolEffect, ...], *, tenant_id: str
    ) -> AsyncGenerator[tuple[bool, ...]]:
        nonlocal held
        assert tenant_id == "tenant-a"
        assert effects[0].receipt == "signed-receipt"
        assert effects[0].proposal == value
        held = True
        try:
            yield (True,)
        finally:
            held = False

    with patch(
        "galadril_vision.connectors.postgres.vector.authorized_gol_reads",
        new=authorized,
    ):
        candidates = await store.find_resolution_candidates(
            [scale, 0.0, 0.0, 0.0],
            "text",
            "tenant-a",
            1,
            connection=connection,
        )
    assert not held
    assert candidates[0].entity_id == "entity-a"
    assert candidates[0].similarity == 1.0


@pytest.mark.anyio
@pytest.mark.parametrize("secret_first", [True, False])
async def test_unreadable_candidates_cannot_displace_readable_ones(
    mock_postgres_client: _ClientMock,
    postgres_config: PostgresConnectorConfig,
    secret_first: bool,
) -> None:
    """Denial is applied before top-k even for a perfect unauthorized match."""
    public = {
        "entity_id": "public",
        "licorne_identity_id": "41",
        "modality": "text",
        "embedding": [0.0, 1.0, 0.0, 0.0],
        "observation_key": "public-source",
    }
    secret = {
        **public,
        "entity_id": "secret",
        "embedding": [1.0, 0.0, 0.0, 0.0],
    }
    rows = [
        ("public", public, "public-receipt", "public-revision"),
        ("secret", secret, "secret-receipt", "secret-revision"),
    ]
    if secret_first:
        rows.reverse()
    connection, _ = _connection_mock(rows)

    @asynccontextmanager
    async def authorized(
        effects: tuple[GolEffect, ...], *, tenant_id: str
    ) -> AsyncGenerator[tuple[bool, ...]]:
        assert tenant_id == "tenant-a"
        yield tuple(effect.receipt != "secret-receipt" for effect in effects)

    store = VectorStore(mock_postgres_client.client, postgres_config)
    with patch(
        "galadril_vision.connectors.postgres.vector.authorized_gol_reads",
        new=authorized,
    ):
        candidates = await store.find_resolution_candidates(
            [1.0, 0.0, 0.0, 0.0],
            "text",
            "tenant-a",
            1,
            connection=connection,
        )
    assert [candidate.entity_id for candidate in candidates] == ["public"]


@pytest.mark.anyio
@pytest.mark.parametrize("count", [1, 16, 128, 512])
async def test_prototype_reads_share_bounded_authorization_batches(
    mock_postgres_client: _ClientMock,
    postgres_config: PostgresConnectorConfig,
    count: int,
) -> None:
    store = VectorStore(mock_postgres_client.client, postgres_config)
    rows = [
        (
            f"entity-{i}",
            {
                "entity_id": f"entity-{i}",
                "licorne_identity_id": str(i + 1),
                "modality": "text",
                "embedding": [1.0, 0.0, 0.0, 0.0],
                "observation_key": "test",
            },
            f"receipt-{i}",
            f"revision-{i}",
        )
        for i in range(count)
    ]
    connection, _ = _connection_mock(rows)
    batch_sizes: list[int] = []

    @asynccontextmanager
    async def authorize(
        effects: tuple[GolEffect, ...], *, tenant_id: str
    ) -> AsyncGenerator[tuple[bool, ...]]:
        assert tenant_id == "tenant-a"
        batch_sizes.append(len(effects))
        yield tuple(effect.instance_id == "entity-0" for effect in effects)

    with patch(
        "galadril_vision.connectors.postgres.vector.authorized_gol_reads",
        new=authorize,
    ):
        candidates = await store.find_resolution_candidates(
            [1.0, 0.0, 0.0, 0.0], "text", "tenant-a", 1, connection=connection
        )
    assert [candidate.entity_id for candidate in candidates] == ["entity-0"]
    assert sum(batch_sizes) == count
    assert max(batch_sizes) <= 64
    assert len(batch_sizes) == (count + 31) // 32


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("revisions", "confirmed"),
    [
        ([("entity-a", "revision-a")], True),
        ([("entity-a", "changed")], False),
        ([], False),
        ([("entity-a", "revision-a"), ("entity-b", "revision-b")], False),
    ],
)
async def test_confirmation_detects_changes_to_even_denied_prototypes(
    mock_postgres_client: _ClientMock,
    postgres_config: PostgresConnectorConfig,
    revisions: list[tuple[str, str]],
    confirmed: bool,
) -> None:
    store = VectorStore(mock_postgres_client.client, postgres_config)
    connection, execute = _connection_mock(revisions)
    snapshot = CandidateSnapshot((), (("entity-a", "revision-a"),))
    assert (
        await store.confirm_resolution_candidates(
            connection, "tenant-a", "text", snapshot
        )
        is confirmed
    )
    call = execute.await_args
    assert call is not None
    statement, parameters = cast("tuple[str, tuple[str, str]]", call.args)
    assert statement.startswith("SELECT entity_id, prototype_revision::text")
    assert parameters == ("tenant-a", "text")


class _ClientMock:
    def __init__(self) -> None:
        self.tenant_connection = MagicMock()
        self.client: PostgresClient = MagicMock(
            spec=PostgresClient, tenant_connection=self.tenant_connection
        )


@pytest.fixture
def mock_postgres_client() -> _ClientMock:
    """Expose the lease factory without accessing a dynamic mock attribute."""
    return _ClientMock()


@pytest.fixture
def postgres_config() -> PostgresConnectorConfig:
    """Use the validated connector and a small vector dimension."""
    return PostgresConnectorConfig(
        database="vision",
        host="localhost",
        user="vision",
        password="test",
        vector_dimensions=4,
        vector_search_timeout_ms=3000,
    )


def _connection_mock(
    rows: Sequence[tuple[object, ...]] = (),
    *,
    cursor: object | None = None,
    registered: bool = True,
) -> tuple[AsyncConnection[TupleRow], AsyncMock]:
    """Expose the prepared SQL cursor and connection-level execute mock."""
    execute = AsyncMock(
        return_value=MagicMock(fetchall=AsyncMock(return_value=rows))
    )
    connection: AsyncConnection[TupleRow] = MagicMock(
        spec=AsyncConnection,
        execute=execute,
        cursor=MagicMock(return_value=nullcontext(cursor)),
        pipeline=MagicMock(return_value=nullcontext()),
        transaction=MagicMock(return_value=nullcontext()),
        _vector_registered=registered,
    )
    return connection, execute


@pytest.mark.anyio
async def test_vector_store_initialization_noop(
    mock_postgres_client: _ClientMock, postgres_config: PostgresConnectorConfig
) -> None:
    """Confirms the initialization lifecycle interface contract executes without collateral operations."""
    store = VectorStore(mock_postgres_client.client, postgres_config)
    await store.initialize()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("embedding", "message"),
    [
        ([], "embedding vector is empty"),
        ([0.1, 0.2], "embedding dimension mismatch"),
    ],
)
async def test_similarity_rejects_invalid_vectors_before_connection(
    mock_postgres_client: _ClientMock,
    postgres_config: PostgresConnectorConfig,
    embedding: list[float],
    message: str,
) -> None:
    store = VectorStore(mock_postgres_client.client, postgres_config)

    with pytest.raises(VectorSearchError, match=message):
        await store.find_similar(embedding, None, "tenant-a")

    mock_postgres_client.tenant_connection.assert_not_called()


@pytest.mark.anyio
@patch("galadril_vision.connectors.postgres.vector.register_vector_async")
async def test_vector_codec_registers_once_across_connection_leases(
    register: AsyncMock,
    mock_postgres_client: _ClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    store = VectorStore(mock_postgres_client.client, postgres_config)
    cursor = MagicMock(execute=AsyncMock(), fetchall=AsyncMock(return_value=[]))
    conn, _ = _connection_mock(cursor=cursor, registered=False)
    mock_postgres_client.tenant_connection.return_value = nullcontext(conn)

    for _ in range(2):
        await store.find_similar([0.1, 0.2, 0.3, 0.4], None, "tenant-a")

    register.assert_awaited_once_with(conn)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("modality", "timeout_ms", "statement_timeout"),
    [(None, 1500, "1500ms"), ("text", -500, "1ms")],
)
async def test_find_similar_applies_the_tenant_transaction_timeout(
    mock_postgres_client: _ClientMock,
    postgres_config: PostgresConnectorConfig,
    modality: str | None,
    timeout_ms: int,
    statement_timeout: str,
) -> None:
    config = postgres_config.model_copy(
        update={"vector_search_timeout_ms": timeout_ms}
    )
    store = VectorStore(mock_postgres_client.client, config)
    execute = AsyncMock()
    cursor = MagicMock(
        execute=execute,
        fetchall=AsyncMock(
            return_value=[("ent-1", 0.92, "text"), ("ent-2", 0.81, "text")]
        ),
    )
    conn, _ = _connection_mock(cursor=cursor)
    mock_postgres_client.tenant_connection.return_value = nullcontext(conn)

    results = await store.find_similar(
        embedding=[0.1, 0.2, 0.3, 0.4],
        modality=modality,
        tenant_id="tenant-a",
        top_k=2,
    )

    assert results == [("ent-1", 0.92), ("ent-2", 0.81)]
    assert execute.await_count == 2
    execute.assert_any_await(
        "SELECT set_config('statement_timeout', %s, true)",
        (statement_timeout,),
    )
    mock_postgres_client.tenant_connection.assert_called_once_with("tenant-a")


@pytest.mark.anyio
async def test_find_resolution_candidates_ignores_unsigned_side_tables(
    mock_postgres_client: _ClientMock, postgres_config: PostgresConnectorConfig
) -> None:
    """Identity and spatial side tables cannot silently enrich signed evidence."""
    store = VectorStore(mock_postgres_client.client, postgres_config)
    connection, execute = _connection_mock([])
    assert (
        await store.find_resolution_candidates(
            [0.1, 0.2, 0.3, 0.4],
            "face",
            "tenant-1",
            2,
            connection=connection,
        )
        == []
    )
    call = execute.await_args
    assert call is not None
    query, params = cast("tuple[str, tuple[str, str]]", call.args)
    assert "identity_prototypes" in query
    assert "gol_receipt IS NOT NULL" in query
    assert "identity_links" not in query
    assert "entity_states" not in query
    assert params == ("tenant-1", "face")


@pytest.mark.anyio
async def test_has_embeddings_conditions(
    mock_postgres_client: _ClientMock, postgres_config: PostgresConnectorConfig
) -> None:
    """Check existence with and without a modality on one tenant lease."""
    store = VectorStore(mock_postgres_client.client, postgres_config)
    cursor = MagicMock(
        execute=AsyncMock(), fetchone=AsyncMock(side_effect=[(1,), None])
    )
    conn, _ = _connection_mock(cursor=cursor)
    mock_postgres_client.tenant_connection.return_value = nullcontext(conn)

    assert await store.has_embeddings(tenant_id="tenant-a", modality=None)
    assert not await store.has_embeddings(
        tenant_id="tenant-a", modality="image"
    )


@pytest.mark.anyio
async def test_store_embeddings_batch_processing(
    mock_postgres_client: _ClientMock, postgres_config: PostgresConnectorConfig
) -> None:
    """Write all authorized embeddings with a single batched cursor call."""
    store = VectorStore(mock_postgres_client.client, postgres_config)
    write = AsyncMock()
    conn, _ = _connection_mock(cursor=MagicMock(executemany=write))
    mock_postgres_client.tenant_connection.return_value = nullcontext(conn)

    await store.store_embeddings_batch([])
    write.assert_not_awaited()

    first = EntityEmbedding(
        tenant_id="tenant-123",
        modality="text",
        vector=[0.1, 0.2, 0.3, 0.4],
        metadata={"timestamp": "2026-03-29T12:00:00+00:00"},
    )
    legacy_metadata = cast(
        "dict[str, JsonValue]", {"timestamp": datetime.now(UTC)}
    )
    second = EntityEmbedding(
        tenant_id="tenant-123",
        modality="text",
        vector=[0.5, 0.6, 0.7, 0.8],
        metadata=legacy_metadata,
    )

    await store.store_embeddings_batch(
        [(first, "entity-A"), (second, "entity-B")]
    )
    write.assert_awaited_once()


@pytest.fixture
def anyio_backend() -> str:
    """Runs async contracts on the production asyncio backend."""
    return "asyncio"


@pytest.mark.anyio
async def test_vector_candidate_reads_require_shared_state_admission(
    mock_postgres_client: _ClientMock, postgres_config: PostgresConnectorConfig
) -> None:
    store = VectorStore(mock_postgres_client.client, postgres_config)
    with pytest.raises(GolDenied):
        await store.find_resolution_candidates([0.1] * 4, "text", "tenant-a", 3)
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
def _admitted_sql_transport(request: pytest.FixtureRequest) -> Iterator[None]:
    """Keeps SQL-shape assertions separate from the real denial boundary tests."""
    if (
        request.node.name
        == "test_vector_candidate_reads_require_shared_state_admission"
    ):
        yield
        return
    with (
        patch(
            "galadril_vision.connectors.postgres.vector.authorized_gol_reads",
            new=_unit_scope,
        ),
        patch(
            "galadril_vision.connectors.postgres.vector.protected_gol_state_effect",
            new=_unit_scope,
        ),
        patch(
            "galadril_vision.connectors.postgres.vector.protected_gol_effects",
            new=_unit_batch,
        ),
        patch(
            "galadril_vision.connectors.postgres.vector.make_gol_state_effect",
            new=_unit_state_effect,
        ),
    ):
        yield


@pytest.mark.anyio
async def test_vector_sql_is_inside_the_live_effect_scope(
    mock_postgres_client: _ClientMock, postgres_config: PostgresConnectorConfig
) -> None:
    """Read permission must remain bound while the SQL result is fetched."""
    held = False

    @asynccontextmanager
    async def scope(**_kwargs: object) -> AsyncGenerator[str]:
        nonlocal held
        held = True
        try:
            yield "unit-receipt"
        finally:
            held = False

    async def execute(*_args: object) -> None:
        assert held, "Vector SQL escaped its live permit"

    cursor = MagicMock(execute=execute, fetchone=AsyncMock(return_value=(1,)))
    conn, _ = _connection_mock(cursor=cursor)
    mock_postgres_client.tenant_connection.return_value = nullcontext(conn)
    with patch(
        "galadril_vision.connectors.postgres.vector.protected_gol_state_effect",
        new=scope,
    ):
        assert await VectorStore(
            mock_postgres_client.client, postgres_config
        ).has_embeddings(tenant_id="tenant-a", modality=None)
    assert not held


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
