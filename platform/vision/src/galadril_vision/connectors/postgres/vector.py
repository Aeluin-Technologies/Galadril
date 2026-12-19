"""Unified embedding storage and similarity search using pgvectorscale."""

from __future__ import annotations

import asyncio
import hashlib
import math
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from json import loads
from typing import TYPE_CHECKING, Final, LiteralString, cast
from uuid import uuid4

import orjson
from galadril_ontology import (
    GolEffect,
    authorized_gol_reads,
    make_gol_state_effect,
    protected_gol_effects,
    protected_gol_state_effect,
)
from galadril_pipeline.embedding_profiles import EmbeddingProfile, Encoder
from opentelemetry import trace
from pgvector.psycopg import register_vector_async
from psycopg import AsyncConnection, sql
from psycopg.rows import TupleRow
from pydantic import BaseModel, ConfigDict, Field, JsonValue
from structlog.stdlib import get_logger

from galadril_vision.common.eskg import eskg_write_effect
from galadril_vision.common.exceptions import VectorSearchError
from galadril_vision.common.types import (
    EmbeddingModality,
    EntityEmbedding,
    normalize_embedding_modality,
    normalize_tenant_id,
    require_same_tenant,
)
from galadril_vision.connectors.postgres.client import limit_effect_transaction

if TYPE_CHECKING:
    from galadril_vision.common.config import PostgresConnectorConfig
    from galadril_vision.connectors.postgres.client import PostgresClient
    from galadril_vision.connectors.postgres.fence import ExecutionFence
    from galadril_vision.identity.contracts import (
        ResolutionDecision,
        SpatialEvidence,
    )

logger = get_logger(__name__)
tracer = trace.get_tracer(__name__)
_MAX_PROTOTYPES = 4096
_MAX_IDENTITY_OUTPUT_BYTES = 1 << 20
# Reserve ten seconds of Gateway's retained effect TTL for transport and release.
_IDENTITY_COMMIT_SECONDS = 20.0
_MAX_READ_BATCH = 32
_MAX_SIMILARITY_RESULTS = 256
# Leave room for the trusted runtime scope and permit metadata on the wire.
_READ_BATCH_BYTES = 152 * 1024
# Match psycopg's default JSONB decoder to preserve signed values.
_decode_json: Callable[[str], object] = loads
# Both discovery and scoring must bind the same admitted observation.
INDEXED_OBSERVATIONS: Final[LiteralString] = """
    FROM entity_embeddings
    WHERE tenant_id = %s AND embedding_profile = %s
      AND metadata->'gol_value'->>'embedding_execution_id' = %s
      AND CASE
        WHEN NOT (metadata->'gol_value' ? 'embedding_remote_identity_sha256')
          THEN metadata->'gol_value'->>'embedding_artifact_sha256'
        WHEN NOT (metadata->'gol_value' ? 'embedding_artifact_sha256')
          THEN 'remote:' || (metadata->'gol_value'->>'embedding_remote_identity_sha256')
      END = %s
      AND metadata->'gol_value'->>'model_name' = %s
      AND metadata->'gol_value'->>'model_version' = %s
      AND modality = ANY(%s::text[])
      AND NULLIF(metadata->>'gol_receipt', '') IS NOT NULL
      AND metadata->'gol_value'->>'tenant_id' = tenant_id
      AND metadata->'gol_value'->>'entity_id' = entity_id
      AND metadata->'gol_value'->>'modality' = modality
      AND metadata->'gol_value'->>'event_id' = NULLIF(metadata->>'event_id', '')
"""
_PROTOTYPE_DOMAIN = sql.SQL("""
    FROM identity_prototypes
    WHERE tenant_id = %s AND modality = %s
      AND gol_value IS NOT NULL AND gol_receipt IS NOT NULL
""")
_DISCOVER_PROTOTYPES = sql.SQL("""
    WITH signed_domain AS NOT MATERIALIZED (
        SELECT entity_id, gol_value, gol_receipt, prototype_revision
        {domain}
    ), budget AS MATERIALIZED (
        SELECT EXISTS (
            SELECT 1 FROM signed_domain
            ORDER BY entity_id LIMIT 1 OFFSET {budget}
        ) AS exceeded
    )
    SELECT entity_id, gol_value::text, gol_receipt, prototype_revision::text
    FROM signed_domain
    WHERE NOT (SELECT exceeded FROM budget)
    UNION ALL SELECT NULL, NULL, NULL, NULL FROM budget WHERE exceeded
    ORDER BY entity_id
""").format(domain=_PROTOTYPE_DOMAIN, budget=sql.Literal(_MAX_PROTOTYPES))
_CONFIRM_PROTOTYPES = sql.SQL("""
    SELECT entity_id, prototype_revision::text
    {domain}
    ORDER BY entity_id
    LIMIT {max_revisions}
""").format(
    domain=_PROTOTYPE_DOMAIN, max_revisions=sql.Literal(_MAX_PROTOTYPES + 1)
)


def _index_modalities(
    profile: EmbeddingProfile, modality: str | EmbeddingModality | None
) -> list[str]:
    """An optional modality can only narrow the approved role."""
    if modality is None:
        return list(profile.index.modalities)
    key = normalize_embedding_modality(modality)
    return [key] if key in profile.index.modalities else []


def indexed_observation_parameters(
    tenant_id: str,
    profile: EmbeddingProfile,
    modality: str | EmbeddingModality | None = None,
) -> tuple[str, str, str, str, str, str, list[str]]:
    """Bind the approved index execution for presence, ranking and causal reads."""
    return (
        tenant_id,
        profile.space_id,
        profile.index.execution_id,
        profile.index.artifact_sha256
        or f"remote:{profile.index.remote_identity_sha256}",
        profile.index.model,
        profile.index.revision,
        _index_modalities(profile, modality),
    )


def _normalize_similarity_vector(vector: Sequence[float]) -> tuple[float, ...]:
    """Rescaling avoids overflow and underflow for finite signed vectors."""
    scale = max(abs(value) for value in vector)
    if scale == 0:
        return ()
    norm = math.sqrt(math.fsum((value / scale) ** 2 for value in vector))
    return tuple(value / scale / norm for value in vector)


def _cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    right_scale = max(abs(value) for value in right)
    if not left or right_scale == 0:
        return 0.0
    right_norm = math.sqrt(
        math.fsum((value / right_scale) ** 2 for value in right)
    )
    similarity = math.fsum(
        a * (b / right_scale / right_norm)
        for a, b in zip(left, right, strict=True)
    )
    return max(-1.0, min(similarity, 1.0))


@dataclass(frozen=True, slots=True)
class IdentityCandidate:
    """Tenant-scoped vector candidate enriched for LI-ESKG resolution."""

    entity_id: str
    similarity: float
    modality: str
    licorne_identity_id: int | None = None
    latitude: float | None = None
    longitude: float | None = None
    accuracy_meters: float = 0.0


@dataclass(frozen=True, slots=True)
class CandidateSnapshot:
    """The ranking and its exact backing catalogue, including denied rows."""

    candidates: tuple[IdentityCandidate, ...]
    revisions: tuple[tuple[str, str], ...]


class _PrototypeValue(BaseModel):
    """Parses the signed storage envelope after the host authorizes its fields."""

    model_config = ConfigDict(
        strict=True,
        extra="forbid",
        allow_inf_nan=False,
        hide_input_in_errors=True,
    )
    entity_id: str
    licorne_identity_id: str = Field(pattern=r"^[0-9]{1,19}$")
    modality: str
    embedding: list[float]
    observation_key: str
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    accuracy_meters: float = Field(default=0.0, ge=0)


def _prototype_read_effect(
    row: tuple[object, ...], target: str
) -> tuple[GolEffect, tuple[str, str]]:
    """Decode one SQL envelope and bind its revision to the signed read."""
    match row:
        case (
            str() as entity_id,
            str() as payload,
            str() as receipt,
            str() as revision,
        ):
            try:
                effect = GolEffect.model_validate(
                    {
                        "operation": "read",
                        "target": target,
                        "destination": "identity_state",
                        "purpose": "identity_resolution",
                        "instanceId": entity_id,
                        "proposal": _decode_json(payload),
                        "receipt": receipt,
                    }
                )
            except ValueError:
                raise VectorSearchError(
                    "Identity provenance unavailable"
                ) from None
        case _:
            raise VectorSearchError("Identity provenance unavailable")

    if effect.proposal is None:
        raise VectorSearchError("Identity provenance unavailable")
    return effect, (entity_id, revision)


@dataclass(frozen=True, slots=True)
class _EmbeddingWrite:
    metadata: dict[str, JsonValue]
    entity_id: str
    row_id: str
    modality: str
    vector: list[float]
    created_at: datetime
    value: dict[str, JsonValue]
    profile: str | None


@dataclass(frozen=True, slots=True)
class IdentityWork:
    """One fenced worker transaction and its exact staged prototype effects."""

    connection: AsyncConnection[TupleRow]
    tenant_id: str
    prototype_effects: list[GolEffect] = field(default_factory=list)


class VectorStore:
    """Manages embedding storage and vector similarity search in PostgreSQL."""

    def __init__(
        self, client: PostgresClient, config: PostgresConnectorConfig
    ) -> None:
        """Initializes the vector store.

        Args:
            client: The Postgres client instance.
            config: Configuration settings for the Postgres connector.
        """
        self._client = client
        self._config = config

    async def initialize(self) -> None:
        """Initializes resources or verifies vector store requirements."""
        pass

    def _statement_timeout_ms(self) -> int:
        """Returns the configured statement timeout in milliseconds.

        Returns:
            The validated timeout, clamped to one millisecond to keep it enabled.
        """
        return max(self._config.vector_search_timeout_ms, 1)

    def _validate_embedding(
        self, embedding: Sequence[float]
    ) -> Sequence[float]:
        """Validates the dimensions of the provided embedding.

        Args:
            embedding: The embedding vector to validate.

        Returns:
            The validated embedding sequence.

        Raises:
            VectorSearchError: If the vector is empty or dimensions do not match.
        """
        if not embedding:
            raise VectorSearchError("embedding vector is empty")
        if len(embedding) != int(self._config.vector_dimensions):
            raise VectorSearchError(
                "embedding dimension mismatch: "
                f"expected {self._config.vector_dimensions}, got {len(embedding)}"
            )
        return embedding

    async def _ensure_vector_registration(
        self, conn: AsyncConnection[TupleRow]
    ) -> None:
        """Registers the pgvector extension handlers on the connection if missing.

        Args:
            conn: The active database connection.
        """
        # Registration follows the physical connection across pool leases.
        connection_state = cast("dict[str, object]", vars(conn))
        if connection_state.get("_vector_registered") is not True:
            await register_vector_async(conn)
            connection_state["_vector_registered"] = True

    async def find_similar(
        self,
        embedding: Sequence[float],
        modality: str | EmbeddingModality | None,
        tenant_id: str,
        top_k: int = 5,
        *,
        profile: EmbeddingProfile,
        query_encoder: Encoder,
    ) -> list[tuple[str, float]]:
        """Executes a similarity search and returns entity IDs and scores.

        Args:
            embedding: Native unit vector returned by the query encoder.
            profile: Registry-approved space for this live tenant operation.
            query_encoder: Observed execution of the query role.
            modality: Optional modality filter.
            tenant_id: Target tenant identifier.
            top_k: Result limit. Nonpositive limits use one result.

        Returns:
            A list of tuples containing the entity ID and similarity score.

        Raises:
            VectorSearchError: If the vector is invalid or the result limit
                exceeds 256.
        """
        rows = await self.find_similar_with_modality(
            embedding=embedding,
            profile=profile,
            query_encoder=query_encoder,
            modality=modality,
            tenant_id=tenant_id,
            top_k=top_k,
        )
        return [(entity_id, similarity) for entity_id, similarity, _ in rows]

    async def find_similar_with_modality(
        self,
        embedding: Sequence[float],
        modality: str | EmbeddingModality | None,
        tenant_id: str,
        top_k: int = 5,
        *,
        profile: EmbeddingProfile,
        query_encoder: Encoder,
    ) -> list[tuple[str, float, str]]:
        """Executes a similarity search and returns entity IDs, scores, and modalities.

        Args:
            embedding: Native unit vector returned by the query encoder.
            profile: Registry-approved space for this live tenant operation.
            query_encoder: Observed execution of the query role.
            modality: Optional modality filter.
            tenant_id: Target tenant identifier.
            top_k: Result limit. Nonpositive limits use one result.

        Returns:
            A list of tuples containing entity ID, similarity score, and modality.

        Raises:
            VectorSearchError: If the vector is invalid or the result limit
                exceeds 256.
        """
        async with protected_gol_state_effect(
            operation="read",
            tenant_id=tenant_id,
            destination="identity_state",
            purpose="identity_resolution",
        ):
            tenant_id = normalize_tenant_id(tenant_id)
            validated_vector = self._validate_embedding(embedding)
            limit = max(int(top_k), 1)
            if limit > _MAX_SIMILARITY_RESULTS:
                raise VectorSearchError("Invalid vector search limit")
            if (
                query_encoder != profile.query
                or len(validated_vector) != profile.dimension
                or not math.isclose(
                    math.fsum(x * x for x in validated_vector),
                    1.0,
                    abs_tol=1e-4,
                )
            ):
                raise VectorSearchError("Incompatible query execution")
            query = sql.SQL("""
                WITH compatible AS MATERIALIZED (
                    SELECT id, entity_id, modality, embedding
                    {observations}
                )
                SELECT entity_id, 1.0 - (
                    CASE WHEN %s THEN embedding <=> %s::real[]::vector
                         ELSE embedding <-> %s::real[]::vector END
                ) AS similarity, modality
                FROM compatible ORDER BY similarity DESC, id LIMIT %s
            """).format(observations=sql.SQL(INDEXED_OBSERVATIONS))
            values = list(validated_vector)
            params = (
                *indexed_observation_parameters(tenant_id, profile, modality),
                profile.metric == "cosine",
                values,
                values,
                limit,
            )

            async with self._client.tenant_connection(tenant_id) as conn:
                await self._ensure_vector_registration(conn)

                async with conn.pipeline():
                    async with conn.cursor() as cur:
                        await cur.execute(
                            "SELECT set_config('statement_timeout', %s, true)",
                            (f"{self._statement_timeout_ms()}ms",),
                        )
                        await cur.execute(query, params)
                        return cast(
                            "list[tuple[str, float, str]]", await cur.fetchall()
                        )

    async def run_identity_work(
        self,
        fence: ExecutionFence,
        resolve: Callable[[IdentityWork], Awaitable[dict[str, JsonValue]]],
    ) -> dict[str, JsonValue]:
        """Run admitted scientific work under one durable catalogue owner.

        Keep the worker's transaction open while computing without locking the
        execution row. Check the current claim again immediately before commit.
        Reacquire live permits for every staged prototype to cover commit itself.
        Journal the computed observations. The controller owns the original record.

        Raises:
            ExecutionFenceLost: The claim cannot acquire or commit this work.
            GolDenied: The exact staged proposals no longer have permission.
            VectorSearchError: The result shape or size exceeds its contract.
        """
        tenant_id = fence.tenant_id
        async with AsyncExitStack() as transaction:
            connection = await transaction.enter_async_context(
                self._client.tenant_connection(tenant_id)
            )
            await fence.enter_identity_work(connection)

            work = IdentityWork(connection=connection, tenant_id=tenant_id)
            output = await resolve(work)
            record = output.get("record")
            if len(output) != 2 or not isinstance(record, dict):
                raise VectorSearchError("Invalid identity source record")
            observations = output.get("data")
            if not isinstance(observations, list) or not all(
                isinstance(observation, dict) for observation in observations
            ):
                raise VectorSearchError("Invalid identity observations")

            observation_wire = orjson.dumps({"data": observations})
            # Keep the existing size bound for the complete result, including
            # the record that Rust restores from the admitted input.
            if (
                len(observation_wire)
                + len(b',"record":')
                + len(orjson.dumps(record))
                > _MAX_IDENTITY_OUTPUT_BYTES
            ):
                raise VectorSearchError(
                    "Identity result exceeds the journal limit"
                )

            output_wire = observation_wire.decode()
            effects = work.prototype_effects or [
                make_gol_state_effect(
                    operation="transfer",
                    tenant_id=tenant_id,
                    destination="identity_compute",
                    purpose="identity_resolution",
                )
            ]

            deadline = (
                asyncio.get_running_loop().time() + _IDENTITY_COMMIT_SECONDS
            )
            async with (
                asyncio.timeout_at(deadline),
                protected_gol_effects(effects, tenant_id=tenant_id),
            ):
                await limit_effect_transaction(connection, deadline)
                await fence.finish_identity_work(connection, output_wire)
                await transaction.aclose()

        return output

    @asynccontextmanager
    async def resolution_transaction(
        self, tenant_id: str, modality: str
    ) -> AsyncGenerator[AsyncConnection[TupleRow]]:
        """Lock a tenant and modality during candidate confirmation and publication.

        Args:
            tenant_id: Tenant whose identity state may change.
            modality: Embedding modality whose catalogue is being confirmed.

        Yields:
            The tenant-scoped connection holding the transaction advisory lock.
        """
        async with self._client.tenant_connection(tenant_id) as connection:
            await self.lock_resolution_catalogue(
                connection, tenant_id, modality
            )
            yield connection

    @staticmethod
    async def lock_resolution_catalogue(
        connection: AsyncConnection[TupleRow], tenant_id: str, modality: str
    ) -> None:
        """Serialize confirmation with the existing modality catalogue writers."""
        tenant_id = normalize_tenant_id(tenant_id)
        modality = normalize_embedding_modality(modality)
        digest = hashlib.blake2b(digest_size=8, person=b"gala-id")
        digest.update(tenant_id.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(modality.encode("utf-8"))
        lock_key = int.from_bytes(digest.digest(), "big", signed=True)

        await connection.execute(
            "SELECT set_config('lock_timeout', %s, true)", ("30s",)
        )
        with tracer.start_as_current_span(
            "vision.identity.lock.wait",
            record_exception=False,
            set_status_on_exception=False,
        ):
            await connection.execute(
                "SELECT pg_advisory_xact_lock(%s)", (lock_key,)
            )

    async def store_identity_prototype_on_connection(
        self,
        connection: AsyncConnection[TupleRow],
        *,
        tenant_id: str,
        modality: str,
        embedding: Sequence[float],
        decision: ResolutionDecision,
        observation_key: str,
        spatial: SpatialEvidence | None = None,
        effects: list[GolEffect] | None = None,
    ) -> None:
        """Publish the prototype on the caller's tenant transaction.

        Args:
            connection: Connection holding the resolution transaction.
            tenant_id: Tenant that owns the prototype.
            modality: Modality of the observed embedding.
            embedding: Vector to snapshot for both authorization and SQL.
            decision: Resolution decision with the durable entity identifiers.
            observation_key: Identifier of the evidence behind the decision.
            spatial: Optional coordinates and uncertainty for this observation.
            effects: Accumulator for the exact writes to reauthorize at commit.

        Raises:
            VectorSearchError: If the prototype is incomplete, lacks a receipt,
                or conflicts with the existing durable mapping.
        """
        if decision.entity_id is None or decision.licorne_identity_id is None:
            raise VectorSearchError("unseen identity prototype is incomplete")
        tenant_id = normalize_tenant_id(tenant_id)
        modality = normalize_embedding_modality(modality)
        vector: list[JsonValue] = list(self._validate_embedding(embedding))
        value: dict[str, JsonValue] = {
            "entity_id": decision.entity_id,
            "licorne_identity_id": str(decision.licorne_identity_id),
            "modality": modality,
            "embedding": vector,
            "observation_key": observation_key,
            "latitude": spatial.latitude if spatial is not None else None,
            "longitude": spatial.longitude if spatial is not None else None,
            "accuracy_meters": spatial.accuracy_meters
            if spatial is not None
            else 0.0,
        }
        async with protected_gol_state_effect(
            operation="write",
            tenant_id=tenant_id,
            destination="identity_state",
            purpose="identity_resolution",
            instance_id=decision.entity_id,
            proposal=value,
        ) as receipt:
            if not receipt:
                raise VectorSearchError(
                    "Identity prototype provenance unavailable"
                )
            await self._ensure_vector_registration(connection)
            cursor = await connection.execute(
                """
                INSERT INTO identity_prototypes (
                    tenant_id, entity_id, licorne_identity_id, modality,
                    embedding, observation_key, gol_value, gol_receipt
                ) VALUES (%s, %s, %s, %s, %s::vector, %s, %s::jsonb, %s)
                ON CONFLICT (tenant_id, entity_id) DO UPDATE
                SET embedding = EXCLUDED.embedding,
                    observation_key = EXCLUDED.observation_key,
                    gol_value = EXCLUDED.gol_value,
                    gol_receipt = EXCLUDED.gol_receipt
                WHERE identity_prototypes.licorne_identity_id =
                      EXCLUDED.licorne_identity_id
                  AND identity_prototypes.modality = EXCLUDED.modality
                RETURNING entity_id
                """,
                (
                    tenant_id,
                    decision.entity_id,
                    decision.licorne_identity_id,
                    modality,
                    vector,
                    observation_key,
                    orjson.dumps(value).decode(),
                    receipt,
                ),
            )
            if await cursor.fetchone() is None:
                raise VectorSearchError(
                    "identity prototype conflicts with durable mapping"
                )

        if effects is not None:
            effects.append(
                make_gol_state_effect(
                    operation="write",
                    tenant_id=tenant_id,
                    destination="identity_state",
                    purpose="identity_resolution",
                    instance_id=decision.entity_id,
                    proposal=value,
                )
            )

            logger.info(
                "identity_prototype_persisted",
                tenant_id=tenant_id,
                modality=modality,
                entity_id=decision.entity_id,
            )

    async def find_resolution_candidates(
        self,
        embedding: Sequence[float],
        modality: str | EmbeddingModality,
        tenant_id: str,
        top_k: int,
        *,
        connection: AsyncConnection[TupleRow] | None = None,
    ) -> list[IdentityCandidate]:
        """Ranks only values whose signed provenance and live read routes pass."""
        snapshot = await self.discover_resolution_candidates(
            embedding, modality, tenant_id, top_k, connection=connection
        )
        return list(snapshot.candidates)

    async def discover_resolution_candidates(
        self,
        embedding: Sequence[float],
        modality: str | EmbeddingModality,
        tenant_id: str,
        top_k: int,
        *,
        connection: AsyncConnection[TupleRow] | None = None,
    ) -> CandidateSnapshot:
        """Ranks admitted prototypes and retains the backing catalogue revisions.

        An owned SQL lease is released before decoding the signed proposals or
        checking Gateway receipts. A caller supplying a connection retains
        responsibility for its transaction. The SQL snapshot checks the catalogue
        count before transferring proposals.

        Args:
            embedding: Query vector matching the configured dimensions.
            modality: Profile normalized to its storage key.
            tenant_id: Tenant whose prototype catalogue is read.
            top_k: Maximum returned candidates, between one and 256.
            connection: Optional tenant-scoped connection owned by the caller.

        Returns:
            Candidates ordered by descending similarity and ascending entity ID
            at equal scores, with revisions for all signed catalogue rows.

        Raises:
            VectorSearchError: If the vector, limit, provenance, catalogue size,
                or serialized prototype exceeds the accepted contract.
        """
        tenant_id = normalize_tenant_id(tenant_id)
        modality_key = normalize_embedding_modality(modality)
        target = make_gol_state_effect(
            operation="read",
            tenant_id=tenant_id,
            destination="identity_state",
            purpose="identity_resolution",
        ).target
        vector = self._validate_embedding(embedding)
        if not all(math.isfinite(value) for value in vector):
            raise VectorSearchError("Invalid identity vector")
        if not 1 <= top_k <= _MAX_SIMILARITY_RESULTS:
            raise VectorSearchError("Invalid identity candidate limit")
        normalized = _normalize_similarity_vector(vector)

        async def read(
            connection: AsyncConnection[TupleRow],
        ) -> list[tuple[object, ...]] | None:
            with tracer.start_as_current_span(
                "vision.identity.sql.discover",
                record_exception=False,
                set_status_on_exception=False,
            ) as span:
                cursor = await connection.execute(
                    _DISCOVER_PROTOTYPES,
                    (tenant_id, modality_key),
                )
                rows: list[tuple[object, ...]] = await cursor.fetchall()
                # Entity IDs and revisions are non-null on catalogue rows.
                if rows == [(None, None, None, None)]:
                    span.set_attribute(
                        "identity.prototype.count", _MAX_PROTOTYPES + 1
                    )
                    return None
                span.set_attribute("identity.prototype.count", len(rows))
                return rows

        if connection is None:
            async with self._client.tenant_connection(tenant_id) as conn:
                rows = await read(conn)
        else:
            rows = await read(connection)
        if rows is None or len(rows) > _MAX_PROTOTYPES:
            raise VectorSearchError("Identity candidate budget exceeded")
        revisions: list[tuple[str, str]] = []
        batches: list[GolEffect] = []
        batch_bytes = 0
        candidates: list[IdentityCandidate] = []

        async def score_batch() -> None:
            async with AsyncExitStack() as stack:
                with tracer.start_as_current_span(
                    "vision.identity.gol.authorize",
                    record_exception=False,
                    set_status_on_exception=False,
                ) as span:
                    span.set_attribute("identity.prototype.count", len(batches))
                    allowed = await stack.enter_async_context(
                        authorized_gol_reads(batches, tenant_id=tenant_id)
                    )
                with tracer.start_as_current_span(
                    "vision.identity.similarity",
                    record_exception=False,
                    set_status_on_exception=False,
                ) as scoring:
                    scoring.set_attribute(
                        "identity.prototype.count", sum(allowed)
                    )
                    candidates.extend(
                        self._score_prototype(effect, modality_key, normalized)
                        for effect, accepted in zip(
                            batches, allowed, strict=True
                        )
                        if accepted
                    )

        for row in rows:
            effect, revision = _prototype_read_effect(row, target)
            revisions.append(revision)
            size = (
                len(
                    orjson.dumps(
                        effect.model_dump(by_alias=True, exclude_none=True)
                    )
                )
                + 1
            )
            if size > _READ_BATCH_BYTES:
                raise VectorSearchError(
                    "Identity prototype exceeds the authorization batch budget"
                )
            if batches and (
                len(batches) >= _MAX_READ_BATCH
                or batch_bytes + size > _READ_BATCH_BYTES
            ):
                await score_batch()
                batches.clear()
                batch_bytes = 0
            batches.append(effect)
            batch_bytes += size
        if batches:
            await score_batch()
        candidates.sort(key=lambda item: (-item.similarity, item.entity_id))
        return CandidateSnapshot(tuple(candidates[:top_k]), tuple(revisions))

    async def confirm_resolution_candidates(
        self,
        connection: AsyncConnection[TupleRow],
        tenant_id: str,
        modality: str,
        snapshot: CandidateSnapshot,
    ) -> bool:
        """Detects updates, insertions and deletions before a decision can commit."""
        with tracer.start_as_current_span(
            "vision.identity.sql.confirm",
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            cursor = await connection.execute(
                _CONFIRM_PROTOTYPES,
                (
                    normalize_tenant_id(tenant_id),
                    normalize_embedding_modality(modality),
                ),
            )
            unchanged = tuple(await cursor.fetchall()) == snapshot.revisions
            span.set_attribute(
                "identity.prototype.snapshot_confirmed", unchanged
            )
            return unchanged

    def _score_prototype(
        self, effect: GolEffect, modality: str, vector: Sequence[float]
    ) -> IdentityCandidate:
        prototype = _PrototypeValue.model_validate(effect.proposal)
        if prototype.entity_id != effect.instance_id:
            raise VectorSearchError("Identity provenance mismatch")
        if prototype.modality != modality:
            raise VectorSearchError("Identity modality mismatch")
        identity = int(prototype.licorne_identity_id)
        if not 0 < identity < (1 << 63):
            raise VectorSearchError("Invalid identity prototype")
        stored = self._validate_embedding(prototype.embedding)
        return IdentityCandidate(
            entity_id=prototype.entity_id,
            similarity=_cosine_similarity(vector, stored),
            modality=modality,
            licorne_identity_id=identity,
            latitude=prototype.latitude,
            longitude=prototype.longitude,
            accuracy_meters=prototype.accuracy_meters,
        )

    async def has_embeddings(
        self,
        *,
        tenant_id: str,
        profile: EmbeddingProfile,
        modality: str | EmbeddingModality | None,
    ) -> bool:
        """Checks whether any embeddings exist matching the criteria.

        Args:
            tenant_id: Target tenant identifier.
            profile: Registry-approved space for this live tenant operation.
            modality: Optional modality filter.

        Returns:
            True if at least one matching record exists, False otherwise.
        """
        async with protected_gol_state_effect(
            operation="read",
            tenant_id=tenant_id,
            destination="identity_state",
            purpose="identity_resolution",
        ):
            tenant_id = normalize_tenant_id(tenant_id)
            query = sql.SQL("""
                SELECT 1 {observations}
                LIMIT 1
            """).format(observations=sql.SQL(INDEXED_OBSERVATIONS))
            params = indexed_observation_parameters(
                tenant_id, profile, modality
            )

            async with self._client.tenant_connection(tenant_id) as conn:
                async with conn.pipeline():
                    async with conn.cursor() as cur:
                        await cur.execute(
                            "SELECT set_config('statement_timeout', %s, true)",
                            (f"{self._statement_timeout_ms()}ms",),
                        )
                        await cur.execute(query, params)
                        result = await cur.fetchone()
                        return result is not None

    async def store_embeddings_batch_on_connection(
        self,
        conn: AsyncConnection[TupleRow],
        records: list[tuple[EntityEmbedding, str]],
        expected_tenant_id: str,
        *,
        gol_target: str | None = None,
    ) -> None:
        """Stores embeddings inside the caller's tenant transaction.

        The live permit covers codec setup and the complete SQL batch. The caller
        owns transaction commit and rollback.
        """
        if not records:
            return
        tenant_id = normalize_tenant_id(expected_tenant_id)
        prepared, effects = self._prepare_embeddings(
            records, tenant_id, gol_target
        )
        async with protected_gol_effects(
            effects, tenant_id=tenant_id
        ) as receipts:
            await self._store_prepared_embeddings(
                conn, prepared, receipts, tenant_id
            )

    @staticmethod
    def _profile(record: EntityEmbedding) -> dict[str, str]:
        if {
            "embedding_profile",
            "embedding_execution_id",
            "embedding_artifact_sha256",
            "embedding_remote_identity_sha256",
            "profile_id",
            "observation_sha256",
            "gol_value",
            "gol_receipt",
        } & record.metadata.keys():
            raise VectorSearchError("Conflicting embedding provenance")
        if record.provenance is None:
            return {}
        record.provenance.check(record.vector)
        return record.provenance.fields()

    @staticmethod
    def profiled_id(
        event_id: str, entity_id: str, space_id: str, target: str
    ) -> str:
        """One vector per authorized target, source event, entity and space."""
        return hashlib.sha256(
            orjson.dumps((event_id, entity_id, space_id, target))
        ).hexdigest()

    async def insert_profiled_observation(
        self,
        conn: AsyncConnection[TupleRow],
        record: EntityEmbedding,
        entity_id: str,
        effects: Sequence[GolEffect],
        *,
        tenant_id: str,
    ) -> bool:
        """Claim a complete observation before mutating its graph or grants.

        The unique space-qualified ID serializes concurrent attempts. A replay
        requires the exact authorized proposals, independent of permit renewal.
        The encompassing tenant transaction rolls back the claim if any later
        part of this observation fails.
        """
        require_same_tenant(tenant_id, record.tenant_id)
        profile = record.provenance
        timestamp = record.metadata.get("timestamp")
        event_id = record.metadata.get("event_id")
        if (
            profile is None
            or not isinstance(timestamp, str)
            or not isinstance(event_id, str)
            or not event_id
            or len(effects) != 5
        ):
            raise VectorSearchError("Incomplete profiled observation")
        created_at = datetime.fromisoformat(timestamp)
        if created_at.tzinfo is None:
            raise VectorSearchError("Invalid observation timestamp")
        event, entity, _, _, write = effects
        if (
            event.instance_id != event_id
            or entity.instance_id != entity_id
            or record.embedding_id
            != self.profiled_id(
                event_id, entity_id, profile.embedding_profile, write.target
            )
            or write
            != self.embedding_write_effect(record, entity_id, write.target)
            or write.instance_id is None
            or write.proposal is None
            or any(
                effect.operation != "write" or effect.destination != "eskg"
                for effect in effects
            )
        ):
            raise VectorSearchError("Inconsistent profiled observation")
        vector = list(self._validate_embedding(record.vector))
        modality = normalize_embedding_modality(record.modality)
        canonical = orjson.dumps(
            [
                effect.model_dump(mode="json", by_alias=True, exclude_none=True)
                for effect in effects
            ],
            option=orjson.OPT_SORT_KEYS,
        )
        metadata = {
            **record.metadata,
            "gol_value": write.proposal,
            "observation_sha256": hashlib.sha256(canonical).hexdigest(),
        }
        async with protected_gol_effects(
            effects, tenant_id=tenant_id
        ) as receipts:
            receipt = receipts[-1]
            if not receipt:
                raise VectorSearchError("Embedding GOL receipt unavailable")
            await self._ensure_vector_registration(conn)
            inserted = await conn.execute(
                """
                INSERT INTO entity_embeddings (
                    tenant_id,id,entity_id,modality,embedding,created_at,embedding_profile,metadata
                ) VALUES (%s,%s,%s,%s,%s::vector,%s,%s,%s::jsonb)
                ON CONFLICT DO NOTHING RETURNING id
            """,
                (
                    tenant_id,
                    write.instance_id,
                    entity_id,
                    modality,
                    vector,
                    created_at,
                    profile.embedding_profile,
                    orjson.dumps({**metadata, "gol_receipt": receipt}).decode(),
                ),
            )
            if await inserted.fetchone() is not None:
                return True
            existing = await conn.execute(
                """
                SELECT 1 FROM entity_embeddings
                WHERE tenant_id=%s AND id=%s AND entity_id=%s AND modality=%s
                  AND embedding=%s::vector AND created_at=%s AND embedding_profile=%s
                  AND metadata - 'gol_receipt' = %s::jsonb
                  AND metadata->>'gol_receipt' <> ''
                FOR SHARE
            """,
                (
                    tenant_id,
                    write.instance_id,
                    entity_id,
                    modality,
                    vector,
                    created_at,
                    profile.embedding_profile,
                    orjson.dumps(metadata).decode(),
                ),
            )
            if await existing.fetchone() is None:
                raise VectorSearchError("Embedding replay conflict")
            return False

    @staticmethod
    def embedding_write_effect(
        record: EntityEmbedding, entity_id: str, target: str
    ) -> GolEffect:
        """Authorizes the exact vector and its structural provenance together."""
        if {
            "tenant_id",
            "entity_id",
            "modality",
            "embedding",
        } & record.metadata.keys():
            raise VectorSearchError("Conflicting embedding provenance")
        vector: list[JsonValue] = list(record.vector)
        return eskg_write_effect(
            target,
            f"embedding:{record.embedding_id}",
            {
                **record.metadata,
                **VectorStore._profile(record),
                "tenant_id": normalize_tenant_id(record.tenant_id),
                "entity_id": entity_id,
                "modality": normalize_embedding_modality(record.modality),
                "embedding": vector,
            },
        )

    def _prepare_embeddings(
        self,
        records: list[tuple[EntityEmbedding, str]],
        tenant_id: str,
        gol_target: str | None = None,
    ) -> tuple[list[_EmbeddingWrite], list[GolEffect]]:
        """Generate IDs once so nested SQL consumes the exact admitted batch."""
        effects: list[GolEffect] = []
        prepared: list[_EmbeddingWrite] = []
        for record, entity_id in records:
            require_same_tenant(tenant_id, record.tenant_id)
            if record.provenance is not None:
                raise VectorSearchError(
                    "Profiled embedding requires a signed observation"
                )
            vector = list(self._validate_embedding(record.vector))
            modality = normalize_embedding_modality(record.modality)
            metadata = record.metadata.copy()
            timestamp = metadata.get("timestamp")
            created_at = datetime.now(UTC) if timestamp is None else timestamp
            if isinstance(created_at, str):
                try:
                    created_at = datetime.fromisoformat(created_at)
                except ValueError:
                    raise VectorSearchError(
                        "Embedding timestamp is invalid"
                    ) from None
            if not isinstance(created_at, datetime):
                raise VectorSearchError("Embedding timestamp is invalid")
            if isinstance(timestamp, datetime):
                metadata["timestamp"] = timestamp.isoformat()

            value: dict[str, JsonValue]
            if gol_target:
                effect = self.embedding_write_effect(
                    record, entity_id, gol_target
                )
                if effect.instance_id is None or effect.proposal is None:
                    raise VectorSearchError(
                        "Embedding GOL proposal unavailable"
                    )
                row_id, value = effect.instance_id, effect.proposal
            else:
                row_id = f"emb_{uuid4().hex}"
                json_vector: list[JsonValue] = list(vector)
                value = {
                    "entity_id": entity_id,
                    "modality": modality,
                    "embedding": json_vector,
                    "metadata": metadata,
                    **self._profile(record),
                }
                effect = make_gol_state_effect(
                    operation="write",
                    tenant_id=tenant_id,
                    destination="eskg",
                    purpose="persistence",
                    derived=True,
                    instance_id=row_id,
                    proposal=value,
                )
            effects.append(effect)
            prepared.append(
                _EmbeddingWrite(
                    metadata,
                    entity_id,
                    row_id,
                    modality,
                    vector,
                    created_at,
                    value,
                    None,
                )
            )
        return prepared, effects

    async def _store_prepared_embeddings(
        self,
        conn: AsyncConnection[TupleRow],
        prepared: list[_EmbeddingWrite],
        receipts: tuple[str | None, ...],
        tenant_id: str,
    ) -> None:
        """Write rows using receipts from the caller's active permit."""
        params: list[
            tuple[str, str, str, list[float], str, str, datetime, str | None]
        ] = []
        for entry, receipt in zip(prepared, receipts, strict=True):
            if not receipt:
                raise VectorSearchError("Embedding GOL receipt unavailable")
            params.append(
                (
                    entry.row_id,
                    entry.entity_id,
                    entry.modality,
                    entry.vector,
                    tenant_id,
                    orjson.dumps(
                        {
                            **entry.metadata,
                            "gol_value": entry.value,
                            "gol_receipt": receipt,
                        }
                    ).decode(),
                    entry.created_at,
                    entry.profile,
                )
            )
        await self._ensure_vector_registration(conn)
        query = sql.SQL("""
            INSERT INTO entity_embeddings (
                id, entity_id, modality, embedding, tenant_id, metadata, created_at, embedding_profile
            ) VALUES (%s, %s, %s, %s::vector, %s, %s::jsonb, %s, %s)
            ON CONFLICT (tenant_id, id, created_at) DO UPDATE
            SET entity_id = EXCLUDED.entity_id, embedding = EXCLUDED.embedding::vector,
                metadata = EXCLUDED.metadata::jsonb, embedding_profile = EXCLUDED.embedding_profile,
                modality = EXCLUDED.modality
            WHERE entity_embeddings.embedding_profile IS NULL
              AND EXCLUDED.embedding_profile IS NULL
        """)
        async with conn.cursor() as cur:
            await cur.executemany(query, params)
            if cur.rowcount != len(params):
                raise VectorSearchError("Embedding write conflict")

    async def store_embeddings_batch(
        self, records: list[tuple[EntityEmbedding, str]]
    ) -> None:
        """Insert a batch in the tenant lease's transaction.

        The GOL permit remains active through commit or rollback.

        Args:
            records: A list of tuples containing the EntityEmbedding and entity ID.
        """
        if not records:
            return

        tenant_id = normalize_tenant_id(records[0][0].tenant_id)
        for record, _ in records:
            require_same_tenant(tenant_id, record.tenant_id)

        prepared, effects = self._prepare_embeddings(records, tenant_id)
        async with protected_gol_effects(
            effects, tenant_id=tenant_id
        ) as receipts:
            async with self._client.tenant_connection(tenant_id) as conn:
                await self._store_prepared_embeddings(
                    conn, prepared, receipts, tenant_id
                )

        logger.debug(
            "embeddings_batch_inserted", tenant_id=tenant_id, count=len(records)
        )
