"""Unit tests targeting vector storage mappings, dimensionality filters, and similarity calculations."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator, Iterator, Sequence
from contextlib import asynccontextmanager, nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from galadril_ontology import GolDenied, GolEffect, make_gol_state_effect
from galadril_pipeline.embedding_profiles import EmbeddingProfile
from galadril_vision.common.config import PostgresConnectorConfig
from galadril_vision.common.exceptions import VectorSearchError
from galadril_vision.common.types import EntityEmbedding
from galadril_vision.connectors.postgres.client import PostgresClient
from galadril_vision.connectors.postgres.fence import ExecutionFence
from galadril_vision.connectors.postgres.vector import (
    CandidateSnapshot,
    IdentityWork,
    VectorStore,
)
from galadril_vision.identity.contracts import ResolutionDecision
from psycopg import AsyncConnection, sql
from psycopg.rows import TupleRow
from pydantic import JsonValue, TypeAdapter


def _space() -> EmbeddingProfile:
    return EmbeddingProfile.model_validate_json(
        Path(
            "platform/pipeline/tests/fixtures/embedding_profile.json"
        ).read_bytes()
    )


@pytest.mark.parametrize(
    "key",
    [
        "embedding_profile",
        "embedding_execution_id",
        "embedding_artifact_sha256",
        "profile_id",
    ],
)
def test_untrusted_metadata_cannot_supply_a_space(key: str) -> None:
    record = EntityEmbedding(
        tenant_id="tenant-a",
        modality="text",
        vector=[1.0],
        metadata={key: "a" * 64},
    )
    with patch(
        "galadril_vision.common.eskg.scoped_instance_id",
        return_value="test-row",
    ):
        with pytest.raises(VectorSearchError, match="Conflicting"):
            VectorStore.embedding_write_effect(
                record, "person", "example::Embedding"
            )


@pytest.mark.anyio
@pytest.mark.parametrize("rejection", [None, "permission", "shape", "size"])
async def test_identity_worker_requires_live_permission_at_commit(
    mock_postgres_client: _ClientMock,
    postgres_config: PostgresConnectorConfig,
    rejection: str | None,
) -> None:
    """The journal and prototypes share one commit inside the fresh permit."""
    revision = "a" * 32
    token = uuid4()
    fence = ExecutionFence.for_command(
        tenant_id="tenant-a",
        pipeline_identity=f"tenant-a/pipeline/{revision}",
        publication_revision=revision,
        step="resolve",
        command_id=uuid4(),
        attempt=0,
        lease_token=token,
        admission="test-admission",
    )
    effect = GolEffect(
        operation="write",
        target="example::IdentityState",
        destination="identity_state",
        purpose="identity_resolution",
        instanceId="entity-a",
        proposal={"entity_id": "entity-a"},
    )
    events: list[str] = []
    output: dict[str, JsonValue] = {
        "record": {"spatial": {"latitude": 0.000000001}},
        "data": [None] if rejection == "shape" else [{"entity_id": "entity-a"}],
    }
    if rejection == "size":
        output["record"] = {"source": "a" * (1 << 20)}

    async def execute(
        statement: str, arguments: tuple[object, ...]
    ) -> SimpleNamespace:
        assert arguments[1:5] == (token, "tenant-a", revision, 0)
        if statement.startswith("SELECT public.vision_enter_identity_work"):
            events.append("enter")
        else:
            assert statement.startswith(
                "SELECT public.vision_finish_identity_work"
            )
            assert arguments[-1] == '{"data":[{"entity_id":"entity-a"}]}'
            events.append("finish")
        return SimpleNamespace(fetchone=AsyncMock(return_value=(True,)))

    connection = MagicMock(spec=AsyncConnection, execute=execute)

    @asynccontextmanager
    async def transaction(
        tenant: str,
    ) -> AsyncGenerator[AsyncConnection[TupleRow]]:
        assert tenant == "tenant-a"
        events.append("transaction")
        try:
            yield connection
        except (GolDenied, VectorSearchError):
            events.append("rollback")
            raise
        else:
            events.append("commit")

    async def resolve(work: IdentityWork) -> dict[str, JsonValue]:
        assert work.connection is connection
        assert work.tenant_id == "tenant-a"
        work.prototype_effects.append(effect)
        events.append("staged")
        return output

    @asynccontextmanager
    async def retain(
        effects: Sequence[GolEffect], *, tenant_id: str
    ) -> AsyncGenerator[tuple[str]]:
        assert effects == [effect]
        assert tenant_id == "tenant-a"
        events.append("permission")
        if rejection == "permission":
            raise GolDenied("Test permission revoked")
        try:
            yield ("verified",)
        finally:
            events.append("release")

    mock_postgres_client.tenant_connection.side_effect = transaction
    store = VectorStore(mock_postgres_client.client, postgres_config)
    with (
        patch(
            "galadril_vision.connectors.postgres.vector.protected_gol_effects",
            new=retain,
        ),
        patch(
            "galadril_vision.connectors.postgres.vector.limit_effect_transaction",
            new=AsyncMock(),
        ),
    ):
        if rejection in {"shape", "size"}:
            match = (
                "Invalid identity observations"
                if rejection == "shape"
                else "Identity result exceeds the journal limit"
            )
            with pytest.raises(VectorSearchError, match=match):
                await store.run_identity_work(fence, resolve)
            assert events == ["transaction", "enter", "staged", "rollback"]
            return

        if rejection == "permission":
            with pytest.raises(GolDenied, match="Test permission revoked"):
                await store.run_identity_work(fence, resolve)
            assert events == [
                "transaction",
                "enter",
                "staged",
                "permission",
                "rollback",
            ]
            return

        assert await store.run_identity_work(fence, resolve) == output

    assert events == [
        "transaction",
        "enter",
        "staged",
        "permission",
        "finish",
        "commit",
        "release",
    ]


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
        [("entity-a", json.dumps(value), "signed-receipt", "revision-a")]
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
        ("public", json.dumps(public), "public-receipt", "public-revision"),
        ("secret", json.dumps(secret), "secret-receipt", "secret-revision"),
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
async def test_prototype_larger_than_one_authorization_batch_is_rejected(
    mock_postgres_client: _ClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    store = VectorStore(mock_postgres_client.client, postgres_config)
    value = {
        "entity_id": "entity-a",
        "licorne_identity_id": "41",
        "modality": "text",
        "embedding": [1.0, 0.0, 0.0, 0.0],
        "observation_key": "x" * 2048,
    }
    connection, _ = _connection_mock(
        [("entity-a", json.dumps(value), "receipt-a", "revision-a")]
    )
    entered = False

    @asynccontextmanager
    async def authorize(
        effects: Sequence[GolEffect], *, tenant_id: str
    ) -> AsyncGenerator[tuple[bool, ...]]:
        nonlocal entered
        entered = True
        yield (True,) * len(effects)

    with (
        patch(
            "galadril_vision.connectors.postgres.vector._READ_BATCH_BYTES", 1024
        ),
        patch(
            "galadril_vision.connectors.postgres.vector.authorized_gol_reads",
            new=authorize,
        ),
        pytest.raises(VectorSearchError, match="authorization batch budget"),
    ):
        await store.discover_resolution_candidates(
            [1.0, 0.0, 0.0, 0.0], "text", "tenant-a", 1, connection=connection
        )

    assert not entered


@pytest.mark.anyio
async def test_equal_similarity_is_ordered_after_the_catalogue_lease(
    mock_postgres_client: _ClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    rows = [
        (
            entity_id,
            json.dumps(
                {
                    "entity_id": entity_id,
                    "licorne_identity_id": str(index),
                    "modality": "text",
                    "embedding": [1.0, 0.0, 0.0, 0.0],
                    "observation_key": f"observation-{index}",
                }
            ),
            f"receipt-{index}",
            f"revision-{index}",
        )
        for index, entity_id in enumerate(("entity-z", "entity-a"), start=1)
    ]
    connection, execute = _connection_mock(rows)
    leased = False

    @asynccontextmanager
    async def connection_scope() -> AsyncGenerator[AsyncConnection[TupleRow]]:
        nonlocal leased
        leased = True
        try:
            yield connection
        finally:
            leased = False

    @asynccontextmanager
    async def authorize(
        effects: Sequence[GolEffect], *, tenant_id: str
    ) -> AsyncGenerator[tuple[bool, ...]]:
        assert tenant_id == "tenant-a"
        assert not leased
        yield (True,) * len(effects)

    mock_postgres_client.tenant_connection.return_value = connection_scope()
    store = VectorStore(mock_postgres_client.client, postgres_config)
    proposal_decoder = TypeAdapter(dict[str, JsonValue])
    decoded_rows = 0

    def decode_prototype(value: str) -> object:
        nonlocal decoded_rows
        assert not leased
        decoded_rows += 1
        return proposal_decoder.validate_json(value)

    with (
        patch(
            "galadril_vision.connectors.postgres.vector._decode_json",
            new=decode_prototype,
        ),
        patch(
            "galadril_vision.connectors.postgres.vector.authorized_gol_reads",
            new=authorize,
        ),
    ):
        result = await store.discover_resolution_candidates(
            [1.0, 0.0, 0.0, 0.0], "Vendor/Text.onnx", "tenant-a", 1
        )

    assert [candidate.entity_id for candidate in result.candidates] == [
        "entity-a"
    ]
    assert result.revisions == (
        ("entity-z", "revision-1"),
        ("entity-a", "revision-2"),
    )
    assert decoded_rows == len(rows)
    query = execute.await_args
    assert query is not None
    arguments: tuple[object, ...] = query.args
    statement, parameters = arguments
    assert isinstance(statement, sql.Composable)
    query_text = statement.as_string(None)
    assert "gol_value::text" in query_text
    assert "ORDER BY entity_id" in query_text
    assert "LIMIT 1 OFFSET 4096" in query_text
    assert parameters == ("tenant-a", "text")


@pytest.mark.anyio
@pytest.mark.parametrize("value", ['{"entity_id":', "null", "[]"])
async def test_malformed_catalogue_values_fail_before_authorization(
    mock_postgres_client: _ClientMock,
    postgres_config: PostgresConnectorConfig,
    value: str,
) -> None:
    store = VectorStore(mock_postgres_client.client, postgres_config)
    connection, _ = _connection_mock(
        [("entity-a", value, "receipt-a", "revision-a")]
    )
    authorize = MagicMock()

    with (
        patch(
            "galadril_vision.connectors.postgres.vector.authorized_gol_reads",
            new=authorize,
        ),
        pytest.raises(
            VectorSearchError, match="Identity provenance unavailable"
        ),
    ):
        await store.discover_resolution_candidates(
            [1.0, 0.0, 0.0, 0.0], "text", "tenant-a", 1, connection=connection
        )

    authorize.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("embedding", "limit", "error"),
    [
        ([1.0, 0.0], 1, "embedding dimension mismatch"),
        ([float("inf"), 0.0, 0.0, 0.0], 1, "Invalid identity vector"),
        ([1.0, 0.0, 0.0, 0.0], 0, "Invalid identity candidate limit"),
        ([1.0, 0.0, 0.0, 0.0], 257, "Invalid identity candidate limit"),
    ],
)
async def test_invalid_identity_queries_never_acquire_a_lease(
    mock_postgres_client: _ClientMock,
    postgres_config: PostgresConnectorConfig,
    embedding: list[float],
    limit: int,
    error: str,
) -> None:
    store = VectorStore(mock_postgres_client.client, postgres_config)

    with pytest.raises(VectorSearchError, match=error):
        await store.discover_resolution_candidates(
            embedding, "text", "tenant-a", limit
        )

    mock_postgres_client.tenant_connection.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "rows",
    [
        [(None, None, None, None)],
        [("entity-a", "{}", "receipt-a", "revision-a")] * 4097,
    ],
)
async def test_identity_catalogue_overflow_fails_before_authorization(
    mock_postgres_client: _ClientMock,
    postgres_config: PostgresConnectorConfig,
    rows: list[tuple[object, ...]],
) -> None:
    store = VectorStore(mock_postgres_client.client, postgres_config)
    connection, _ = _connection_mock(rows)

    authorize = MagicMock()
    with (
        patch(
            "galadril_vision.connectors.postgres.vector.authorized_gol_reads",
            new=authorize,
        ),
        pytest.raises(
            VectorSearchError, match="Identity candidate budget exceeded"
        ),
    ):
        await store.discover_resolution_candidates(
            [1.0, 0.0, 0.0, 0.0], "text", "tenant-a", 1, connection=connection
        )

    authorize.assert_not_called()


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
            json.dumps(
                {
                    "entity_id": f"entity-{i}",
                    "licorne_identity_id": str(i + 1),
                    "modality": "text",
                    "embedding": [1.0, 0.0, 0.0, 0.0],
                    "observation_key": "test",
                }
            ),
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
    arguments: tuple[object, ...] = call.args
    statement, parameters = arguments
    assert isinstance(statement, sql.Composable)
    assert (
        statement.as_string(None)
        .lstrip()
        .startswith("SELECT entity_id, prototype_revision::text")
    )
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
        await store.find_similar(
            embedding,
            None,
            "tenant-a",
            profile=_space(),
            query_encoder=_space().query,
        )

    mock_postgres_client.tenant_connection.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("modality", [None, "text"])
async def test_similarity_limits_result_budget_before_tenant_connection(
    mock_postgres_client: _ClientMock,
    postgres_config: PostgresConnectorConfig,
    modality: str | None,
) -> None:
    store = VectorStore(mock_postgres_client.client, postgres_config)
    mock_postgres_client.tenant_connection.side_effect = AssertionError(
        "An oversized search must not acquire a tenant lease"
    )

    with pytest.raises(VectorSearchError, match="Invalid vector search limit"):
        await store.find_similar(
            [0.1, 0.2, 0.3, 0.4],
            modality,
            "tenant-a",
            top_k=257,
            profile=_space(),
            query_encoder=_space().query,
        )

    mock_postgres_client.tenant_connection.assert_not_called()


@pytest.mark.anyio
async def test_query_cannot_use_index_encoder(
    mock_postgres_client: _ClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    store = VectorStore(
        mock_postgres_client.client,
        postgres_config.model_copy(update={"vector_dimensions": 1024}),
    )
    with pytest.raises(VectorSearchError, match="Incompatible"):
        await store.find_similar(
            [1.0] + [0.0] * 1023,
            None,
            "tenant-a",
            profile=_space(),
            query_encoder=_space().index,
        )
    mock_postgres_client.tenant_connection.assert_not_called()


@pytest.mark.anyio
@patch("galadril_vision.connectors.postgres.vector.register_vector_async")
async def test_vector_codec_registers_once_across_connection_leases(
    register: AsyncMock,
    mock_postgres_client: _ClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    store = VectorStore(
        mock_postgres_client.client,
        postgres_config.model_copy(update={"vector_dimensions": 1024}),
    )
    cursor = MagicMock(execute=AsyncMock(), fetchall=AsyncMock(return_value=[]))
    conn, _ = _connection_mock(cursor=cursor, registered=False)
    mock_postgres_client.tenant_connection.return_value = nullcontext(conn)

    for _ in range(2):
        await store.find_similar(
            [1.0] + [0.0] * 1023,
            None,
            "tenant-a",
            profile=_space(),
            query_encoder=_space().query,
        )

    register.assert_awaited_once_with(conn)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("modality", "timeout_ms", "statement_timeout", "top_k", "limit"),
    [(None, 1500, "1500ms", 0, 1), ("text", -500, "1ms", 256, 256)],
)
async def test_find_similar_applies_the_tenant_transaction_timeout(
    mock_postgres_client: _ClientMock,
    postgres_config: PostgresConnectorConfig,
    modality: str | None,
    timeout_ms: int,
    statement_timeout: str,
    top_k: int,
    limit: int,
) -> None:
    config = postgres_config.model_copy(
        update={
            "vector_search_timeout_ms": timeout_ms,
            "vector_dimensions": 1024,
        }
    )
    store = VectorStore(mock_postgres_client.client, config)
    execute = AsyncMock()
    rows = [("ent-1", 0.92, "text"), ("ent-2", 0.81, "text")][:limit]
    cursor = MagicMock(
        execute=execute,
        fetchall=AsyncMock(return_value=rows),
    )
    conn, _ = _connection_mock(cursor=cursor)
    mock_postgres_client.tenant_connection.return_value = nullcontext(conn)

    results = await store.find_similar(
        embedding=[1.0] + [0.0] * 1023,
        profile=_space(),
        query_encoder=_space().query,
        modality=modality,
        tenant_id="tenant-a",
        top_k=top_k,
    )

    assert results == [("ent-1", 0.92), ("ent-2", 0.81)][:limit]
    assert execute.await_count == 2
    execute.assert_any_await(
        "SELECT set_config('statement_timeout', %s, true)",
        (statement_timeout,),
    )
    arguments: tuple[object, ...] = execute.await_args_list[-1].args
    query, parameters = arguments
    assert isinstance(query, sql.Composable)
    text = query.as_string(None)
    assert "compatible AS MATERIALIZED" in text
    assert "embedding_profile = %s" in text
    assert (
        "embedding_execution_id" in text and "embedding_artifact_sha256" in text
    )
    assert isinstance(parameters, tuple)
    assert parameters[:6] == (
        "tenant-a",
        _space().space_id,
        _space().index.execution_id,
        _space().index.artifact_sha256,
        _space().index.model,
        _space().index.revision,
    )
    assert parameters[-1] == limit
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
    arguments: tuple[object, ...] = call.args
    statement, params = arguments
    assert isinstance(statement, sql.Composable)
    query = statement.as_string(None)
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

    assert await store.has_embeddings(
        tenant_id="tenant-a", modality=None, profile=_space()
    )
    assert not await store.has_embeddings(
        tenant_id="tenant-a", modality="image", profile=_space()
    )


@pytest.mark.anyio
async def test_store_embeddings_batch_processing(
    mock_postgres_client: _ClientMock, postgres_config: PostgresConnectorConfig
) -> None:
    """Write all authorized embeddings with a single batched cursor call."""
    store = VectorStore(mock_postgres_client.client, postgres_config)
    write = AsyncMock()
    conn, _ = _connection_mock(cursor=MagicMock(executemany=write, rowcount=2))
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


@pytest.mark.anyio
@pytest.mark.parametrize("fails", [False, True])
async def test_batch_keeps_one_permit_through_the_tenant_transaction(
    mock_postgres_client: _ClientMock,
    postgres_config: PostgresConnectorConfig,
    fails: bool,
) -> None:
    entries = 0
    active = 0
    completion: list[str] = []

    @asynccontextmanager
    async def authorize(
        effects: Sequence[GolEffect], *, tenant_id: str
    ) -> AsyncGenerator[tuple[str, ...]]:
        nonlocal active, entries
        assert tenant_id == "tenant-a"
        entries += 1
        active += 1
        try:
            yield ("batch-receipt",) * len(effects)
        finally:
            active -= 1

    async def write(
        _statement: object,
        rows: list[
            tuple[str, str, str, list[float], str, str, datetime, str | None]
        ],
    ) -> None:
        assert active
        (row,) = rows
        assert row[2:5] == ("text", [0.1, 0.2, 0.3, 0.4], "tenant-a")
        assert '"gol_receipt":"batch-receipt"' in row[5]
        if fails:
            raise RuntimeError("fixture insert failed")

    execute = AsyncMock(side_effect=write)
    conn, _ = _connection_mock(
        cursor=MagicMock(executemany=execute, rowcount=1)
    )

    @asynccontextmanager
    async def lease() -> AsyncGenerator[AsyncConnection[TupleRow]]:
        assert active == 1
        try:
            yield conn
        except RuntimeError:
            assert active == 1
            completion.append("rollback")
            raise
        else:
            assert active == 1
            completion.append("commit")

    mock_postgres_client.tenant_connection.return_value = lease()
    store = VectorStore(mock_postgres_client.client, postgres_config)
    embedding = EntityEmbedding(
        tenant_id="tenant-a",
        modality="Vendor/Text.onnx",
        vector=[0.1, 0.2, 0.3, 0.4],
    )

    outcome = (
        pytest.raises(RuntimeError, match="fixture insert failed")
        if fails
        else nullcontext()
    )
    with (
        patch(
            "galadril_vision.connectors.postgres.vector.protected_gol_effects",
            new=authorize,
        ),
        patch.object(
            conn,
            "transaction",
            side_effect=AssertionError("The tenant lease owns the transaction"),
        ),
        outcome,
    ):
        await store.store_embeddings_batch([(embedding, "entity-a")])

    execute.assert_awaited_once()
    assert completion == ["rollback" if fails else "commit"]
    assert entries == 1
    assert active == 0


@pytest.mark.anyio
async def test_explicit_embedding_publishes_the_admitted_row_and_proposal(
    mock_postgres_client: _ClientMock, postgres_config: PostgresConnectorConfig
) -> None:
    store = VectorStore(mock_postgres_client.client, postgres_config)
    embedding = EntityEmbedding(
        embedding_id="embedding-a",
        tenant_id="tenant-a",
        modality="Vendor/Text.onnx",
        vector=[0.1, 0.2, 0.3, 0.4],
        metadata={"timestamp": "2026-03-29T12:00:00+00:00"},
    )
    proposals: list[dict[str, JsonValue]] = []

    @asynccontextmanager
    async def authorize(
        effects: Sequence[GolEffect], *, tenant_id: str
    ) -> AsyncGenerator[tuple[str, ...]]:
        (effect,) = effects
        assert tenant_id == "tenant-a"
        assert effect.target == "example::Embedding"
        assert effect.instance_id == "scoped-embedding"
        assert effect.proposal is not None
        proposals.append(effect.proposal)
        yield ("signed-receipt",)

    async def write(
        _statement: object,
        rows: list[
            tuple[str, str, str, list[float], str, str, datetime, str | None]
        ],
    ) -> None:
        (row,) = rows
        assert row[:5] == (
            "scoped-embedding",
            "entity-a",
            "text",
            embedding.vector,
            "tenant-a",
        )
        metadata = TypeAdapter(dict[str, JsonValue]).validate_json(row[5])
        assert metadata["gol_value"] == proposals[0]
        assert metadata["gol_receipt"] == "signed-receipt"
        assert row[7] is None
        assert row[6] == datetime(2026, 3, 29, 12, tzinfo=UTC)

    execute = AsyncMock(side_effect=write)
    conn, _ = _connection_mock(
        cursor=MagicMock(executemany=execute, rowcount=1)
    )
    with (
        patch(
            "galadril_vision.common.eskg.scoped_instance_id",
            return_value="scoped-embedding",
        ),
        patch(
            "galadril_vision.connectors.postgres.vector.protected_gol_effects",
            new=authorize,
        ),
    ):
        await store.store_embeddings_batch_on_connection(
            conn,
            [(embedding, "entity-a")],
            "tenant-a",
            gol_target="example::Embedding",
        )

    execute.assert_awaited_once()
    mock_postgres_client.tenant_connection.assert_not_called()


@pytest.mark.anyio
async def test_legacy_write_cannot_replace_profiled_row(
    mock_postgres_client: _ClientMock,
    postgres_config: PostgresConnectorConfig,
) -> None:
    store = VectorStore(mock_postgres_client.client, postgres_config)
    conn, _ = _connection_mock(
        cursor=MagicMock(executemany=AsyncMock(), rowcount=0)
    )
    with pytest.raises(VectorSearchError, match="conflict"):
        await store.store_embeddings_batch_on_connection(
            conn,
            [
                (
                    EntityEmbedding(
                        tenant_id="tenant-a", vector=[1.0, 0.0, 0.0, 0.0]
                    ),
                    "entity",
                )
            ],
            "tenant-a",
        )


@pytest.mark.anyio
@pytest.mark.parametrize("timestamp", ["not-a-timestamp", "", 0, False, 123])
async def test_invalid_embedding_timestamp_is_a_domain_error(
    mock_postgres_client: _ClientMock,
    postgres_config: PostgresConnectorConfig,
    timestamp: JsonValue,
) -> None:
    mock_postgres_client.tenant_connection.side_effect = AssertionError(
        "Invalid embedding timestamps cannot acquire a lease"
    )
    store = VectorStore(mock_postgres_client.client, postgres_config)
    embedding = EntityEmbedding(
        tenant_id="tenant-a",
        modality="text",
        vector=[0.1, 0.2, 0.3, 0.4],
        metadata={"timestamp": timestamp},
    )
    with pytest.raises(
        VectorSearchError, match="Embedding timestamp is invalid"
    ):
        await store.store_embeddings_batch([(embedding, "entity-a")])

    mock_postgres_client.tenant_connection.assert_not_called()


@pytest.fixture
def anyio_backend() -> str:
    """Runs async contracts on the production asyncio backend."""
    return "asyncio"


@pytest.mark.anyio
async def test_vector_candidate_reads_require_shared_state_admission(
    mock_postgres_client: _ClientMock, postgres_config: PostgresConnectorConfig
) -> None:
    store = VectorStore(mock_postgres_client.client, postgres_config)
    with (
        patch(
            "galadril_vision.connectors.postgres.vector.make_gol_state_effect",
            new=make_gol_state_effect,
        ),
        pytest.raises(GolDenied),
    ):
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
def _admitted_sql_transport() -> Iterator[None]:
    """Keeps SQL-shape assertions separate from the real denial boundary tests."""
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
        ).has_embeddings(tenant_id="tenant-a", modality=None, profile=_space())
    assert not held


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
