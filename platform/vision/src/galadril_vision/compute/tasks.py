"""Asynchronous Postgres batch operations for processing pipeline metadata."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from itertools import repeat
from typing import (
    TYPE_CHECKING,
    Annotated,
    Literal,
    NamedTuple,
    NotRequired,
    TypedDict,
    cast,
)

import orjson
from galadril_ontology import GolDenied, GolEffect
from psycopg import AsyncConnection
from psycopg.rows import TupleRow
from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    JsonValue,
    TypeAdapter,
    ValidationError,
)
from structlog.stdlib import get_logger

from galadril_vision.common.config import PostgresConnectorConfig
from galadril_vision.common.eskg import (
    GraphNodeKind,
    resolve_gol_reference,
)
from galadril_vision.common.exceptions import TenantIsolationError
from galadril_vision.common.types import (
    EmbeddingProvenance,
    EntityEmbedding,
    EntityStateRecord,
    EventRecord,
    EventType,
    GraphEdge,
    GraphVertex,
    normalize_embedding_modality,
    normalize_tenant_id,
)
from galadril_vision.compute.helpers import (
    build_state_value,
    document_evidence,
    extract_embedding_items,
    pad_embedding_if_needed,
    source_metadata,
    vector_dimensions,
    vector_search_timeout_seconds,
)
from galadril_vision.connectors.postgres.client import PostgresClient
from galadril_vision.connectors.postgres.graph import GraphStore
from galadril_vision.connectors.postgres.vector import (
    IdentityCandidate,
    VectorStore,
)
from galadril_vision.identity.contracts import (
    CandidateEvidence,
    IdentityResolutionError,
    IdentityResolver,
    ResolutionDecision,
    ResolutionRequest,
    SpatialEvidence,
)

if TYPE_CHECKING:
    from galadril_vision.connectors.postgres.fence import ExecutionFence
    from galadril_vision.connectors.postgres.vector import IdentityWork

logger = get_logger(__name__)
_GOL_VALUE = TypeAdapter(dict[str, JsonValue])
_PROFILE_VECTOR = TypeAdapter(
    Annotated[list[FiniteFloat], Field(min_length=1024, max_length=1024)],
    config=ConfigDict(hide_input_in_errors=True),
)
# The Gateway issues at most 64 effects per retained transaction permit.
_MAX_SINK_EFFECTS = 64
# Gateway expires effect permits after 30 seconds. Leave time to finish.
_FENCED_SINK_EFFECT_SECONDS = 20.0


class PostgresStores(NamedTuple):
    """The connected client and stores sharing its actor-local ownership."""

    client: PostgresClient
    vector: VectorStore
    graph: GraphStore


@dataclass(slots=True)
class PostgresRuntimeState:
    """Publish the complete store group after successful pool initialization."""

    stores: PostgresStores | None = None
    init_lock: asyncio.Lock | None = None


def _clone_postgres_config(
    postgres_config: PostgresConnectorConfig,
) -> PostgresConnectorConfig:
    """Clones the postgres configuration object while sanitizing connection pool ranges."""
    min_connections = max(postgres_config.min_connections, 1)
    max_connections = max(
        postgres_config.max_connections,
        min_connections,
    )
    return postgres_config.model_copy(
        update={
            "min_connections": min_connections,
            "max_connections": max_connections,
        }
    )


async def get_pg_stores(
    postgres_config: PostgresConnectorConfig, state: PostgresRuntimeState
) -> PostgresStores:
    """Open one pool after composing both stores or return the ready group."""
    if state.stores is not None:
        return state.stores

    if state.init_lock is None:
        state.init_lock = asyncio.Lock()

    async with state.init_lock:
        if state.stores is not None:
            return state.stores

        config = _clone_postgres_config(postgres_config)
        logger.debug(
            "before_get_pg",
            min_connections=config.min_connections,
            max_connections=config.max_connections,
        )
        client = PostgresClient(config)
        stores = PostgresStores(
            client=client,
            vector=VectorStore(client, config),
            graph=GraphStore(client, config),
        )

        await client.connect(initialize_database_infrastructure=False)

        state.stores = stores
        logger.info(
            "postgres_pool_initialized_on_worker",
            min_connections=config.min_connections,
            max_connections=config.max_connections,
        )
        return stores


def _vector_concurrency_limit(
    postgres_config: PostgresConnectorConfig, item_count: int
) -> int:
    """Bound concurrent work by both the pool and the available items."""
    return max(1, min(postgres_config.max_connections, item_count))


async def _resolve_and_confirm_identity(
    *,
    vector_store: VectorStore,
    resolver: IdentityResolver,
    tenant_id: str,
    modality: str,
    embedding: Sequence[float],
    top_k: int,
    timeout_seconds: float,
    request_for: Callable[[Sequence[IdentityCandidate]], ResolutionRequest],
    identity_work: IdentityWork | None,
) -> ResolutionDecision:
    """Resolve outside the lock and publish only against a confirmed snapshot.

    The owned transaction also includes discovery and scientific execution.
    The modality lock covers confirmation and prototype publication.
    The resolver can be called again when the catalogue changes before the lock
    was acquired, so inference must have no durable side effects.

    Raises:
        IdentityResolutionError: Discovery failed or the catalogue never
            stabilized within the confirmation limit.
    """
    for _ in range(4):
        try:
            snapshot = await asyncio.wait_for(
                vector_store.discover_resolution_candidates(
                    embedding=embedding,
                    modality=modality,
                    tenant_id=tenant_id,
                    top_k=top_k,
                    connection=identity_work.connection
                    if identity_work
                    else None,
                ),
                timeout=timeout_seconds,
            )
        except TimeoutError:
            logger.warning(
                "identity.candidate_search.failed", reason="deadline"
            )
            raise IdentityResolutionError(
                "candidate discovery timed out"
            ) from None
        except Exception:
            logger.warning("identity.candidate_search.failed", reason="backend")
            raise IdentityResolutionError(
                "candidate discovery failed"
            ) from None

        request = request_for(snapshot.candidates)
        decision = await resolver.resolve(request)

        confirmation = (
            vector_store.resolution_transaction(tenant_id, modality)
            if identity_work is None
            else nullcontext(identity_work.connection)
        )
        async with confirmation as connection:
            if identity_work is not None:
                await vector_store.lock_resolution_catalogue(
                    connection, tenant_id, modality
                )

            if not await vector_store.confirm_resolution_candidates(
                connection, tenant_id, modality, snapshot
            ):
                continue

            if (
                decision.entity_id is not None
                and decision.licorne_identity_id is not None
                and not any(
                    candidate.entity_id == decision.entity_id
                    for candidate in snapshot.candidates
                )
            ):
                publish = vector_store.store_identity_prototype_on_connection
                if identity_work is not None:
                    publish = partial(
                        publish, effects=identity_work.prototype_effects
                    )
                await publish(
                    connection,
                    tenant_id=tenant_id,
                    modality=modality,
                    embedding=embedding,
                    decision=decision,
                    observation_key=request.observation_key,
                    spatial=request.spatial,
                )

        return decision

    raise IdentityResolutionError(
        "identity candidate domain changed during confirmation"
    )


class _PendingResolution(NamedTuple):
    """The output envelope and source evidence owned by one batch worker."""

    item: dict[str, object]
    tenant_id: str
    modality: str
    record: Mapping[str, object]
    ordinal: int


async def _resolve_item(
    pending: _PendingResolution,
    *,
    vector_store: VectorStore,
    postgres_config: PostgresConnectorConfig,
    resolver: IdentityResolver | None,
    threshold: float,
    candidate_top_k: int,
    identity_work: IdentityWork | None,
) -> None:
    """Resolve one worker-owned envelope and attach the decision for the sink."""
    item, tenant_id_val, modality_key, record, ordinal = pending
    padded_vector = pad_embedding_if_needed(
        item["embedding"],
        expected_dim=vector_dimensions(postgres_config),
    )
    if padded_vector is None:
        return

    item["embedding"] = padded_vector
    spatial = _spatial_evidence(record.get("spatial"))
    probability = _pipeline_probability(item)
    record_id = str(record.get("record_id") or "record")
    observation_key = f"{record_id}:{modality_key}:{ordinal}"

    if resolver is not None:

        def request_for(
            candidates: Sequence[IdentityCandidate],
        ) -> ResolutionRequest:
            return ResolutionRequest(
                tenant_id=tenant_id_val,
                observation_key=observation_key,
                source=str(record.get("source") or "unknown"),
                modality=modality_key,
                event_time_micros=_event_time_micros(record.get("timestamp")),
                pipeline_probability=probability,
                candidates=tuple(
                    CandidateEvidence(
                        entity_id=candidate.entity_id,
                        similarity=candidate.similarity,
                        licorne_identity_id=candidate.licorne_identity_id,
                        spatial=_candidate_spatial(candidate),
                    )
                    for candidate in candidates
                ),
                spatial=spatial,
                vector_similarity_midpoint=threshold,
            )

        decision = await _resolve_and_confirm_identity(
            vector_store=vector_store,
            resolver=resolver,
            tenant_id=tenant_id_val,
            modality=modality_key,
            embedding=padded_vector,
            top_k=candidate_top_k,
            timeout_seconds=vector_search_timeout_seconds(postgres_config),
            request_for=request_for,
            identity_work=identity_work,
        )
    else:
        try:
            candidates = await asyncio.wait_for(
                vector_store.find_resolution_candidates(
                    embedding=padded_vector,
                    modality=modality_key,
                    tenant_id=tenant_id_val,
                    top_k=candidate_top_k,
                ),
                timeout=vector_search_timeout_seconds(postgres_config),
            )
        except TimeoutError:
            logger.warning(
                "identity.candidate_search.failed", reason="deadline"
            )
            raise IdentityResolutionError(
                "candidate search timed out; refusing to create an "
                "identity from an unverified empty domain"
            ) from None
        except Exception:
            logger.warning("identity.candidate_search.failed", reason="backend")
            raise IdentityResolutionError(
                "candidate search failed; refusing to create an "
                "identity from an unverified empty domain"
            ) from None

        if candidates and candidates[0].similarity >= threshold:
            item["resolved_entity_id"] = candidates[0].entity_id
            item["is_unknown"] = False
            item["resolution_action"] = "assign_legacy"
        else:
            item["resolved_entity_id"] = _fallback_entity_id(
                tenant_id_val,
                record_id,
                modality_key,
                ordinal,
            )
            item["is_unknown"] = True
            item["resolution_action"] = "create_legacy"
        return

    item.update(
        {
            "resolved_entity_id": decision.entity_id,
            "is_unknown": decision.entity_id is None,
            "resolution_action": decision.action,
            "resolution_probability": decision.selected_probability,
            "resolution_probabilities": decision.probabilities,
            "licorne_identity_id": decision.licorne_identity_id,
            "licorne_observation_id": decision.observation_id,
            "licorne_decision_id": decision.decision_id,
            "licorne_inference_id": decision.inference_id,
            "licorne_version": decision.final_version,
            "licorne_created_identity": decision.created_identity,
            "licorne_iterations": decision.iterations,
            "licorne_residual": decision.residual,
            "licorne_exact": decision.exact,
            "h3_cell": decision.h3_cell,
        }
    )
    if spatial is not None:
        item["spatial"] = {
            "latitude": spatial.latitude,
            "longitude": spatial.longitude,
            "accuracy_meters": spatial.accuracy_meters,
        }


async def resolve_entities_batch(
    *,
    state: PostgresRuntimeState,
    postgres_config: PostgresConnectorConfig,
    inference_results: Sequence[Mapping[str, object]],
    tenant_ids: Sequence[str],
    modality: str,
    threshold: float,
    resolver: IdentityResolver | None = None,
    records: Sequence[Mapping[str, object]] | None = None,
    candidate_top_k: int = 8,
    identity_work: IdentityWork | None = None,
) -> list[list[dict[str, object]]]:
    """Resolve inference results against their admitted tenant and evidence.

    Args:
        state: Worker-owned cache for the database connection and stores.
        postgres_config: Store settings and available candidate search slots.
        inference_results: Read-only model results in observation order.
        tenant_ids: Tenant owning each model result.
        modality: Fallback modality when the model does not name one.
        threshold: Similarity midpoint for the requested modality.
        resolver: Native identity resolver when enabled for the pipeline.
        records: Optional read-only source evidence aligned with the results.
        candidate_top_k: Maximum candidates retained per model result.
        identity_work: Transaction exclusively owned by an admitted Rust claim.

    Returns:
        Resolved items in input order, including empty results. Resolution
        fields are appended to output envelopes owned by the batch workers.

    Raises:
        TenantIsolationError: Input rows lack aligned tenant or source evidence.
        IdentityResolutionError: Candidate lookup or native inference failed.
        ValueError: The similarity threshold or candidate limit is invalid.
        asyncio.CancelledError: The batch was cancelled. Started workers are
            joined before cancellation propagates.
    """
    if not -1.0 <= threshold <= 1.0:
        raise ValueError(
            "vector similarity midpoint must be within [-1.0, 1.0]"
        )
    if not 1 <= candidate_top_k <= 256:
        raise ValueError("candidate_top_k must be within [1, 256]")

    if identity_work is not None and (
        resolver is None
        or any(tenant_id != identity_work.tenant_id for tenant_id in tenant_ids)
    ):
        raise TenantIsolationError(
            "Identity work requires the native resolver and its transaction tenant"
        )

    resolved_batch, pending_resolutions = _prepare_resolution_inputs(
        inference_results, tenant_ids, records, modality
    )
    if pending_resolutions:
        _, vector_store, _ = await get_pg_stores(postgres_config, state)
        worker_limit = (
            1
            if identity_work is not None
            else _vector_concurrency_limit(
                postgres_config, len(pending_resolutions)
            )
        )
        logger.info(
            "identity.batch.started",
            items=len(pending_resolutions),
            workers=worker_limit,
        )

        pending = iter(pending_resolutions)

        async def run_worker() -> None:
            # Claim the next item on the event loop before yielding to I/O.
            for item in pending:
                await _resolve_item(
                    item,
                    vector_store=vector_store,
                    postgres_config=postgres_config,
                    resolver=resolver,
                    threshold=threshold,
                    candidate_top_k=candidate_top_k,
                    identity_work=identity_work,
                )

        if identity_work is not None:
            await run_worker()
            logger.info(
                "identity.batch.completed", items=len(pending_resolutions)
            )
            return resolved_batch

        workers: list[asyncio.Task[None]] = []
        try:
            async with asyncio.TaskGroup() as group:
                for _ in range(worker_limit):
                    workers.append(group.create_task(run_worker()))
        except ExceptionGroup as failure:
            # Keep the normal single-error contract after all siblings drain.
            if len(failure.exceptions) == 1:
                raise failure.exceptions[0] from None
            raise

        if any(worker.cancelled() for worker in workers):
            raise asyncio.CancelledError

        logger.info("identity.batch.completed", items=len(pending_resolutions))

    return resolved_batch


def _profile(
    source: Mapping[str, object], vector: object
) -> EmbeddingProvenance | None:
    """Reject partial or malformed evidence before legacy padding can occur."""
    if not {
        "embedding_profile",
        "embedding_execution_id",
        "embedding_artifact_sha256",
        "embedding_remote_identity_sha256",
    }.intersection(source):
        return None
    profile = EmbeddingProvenance.model_validate(
        {key: source.get(key) for key in EmbeddingProvenance.model_fields}
    )
    profile.check(_PROFILE_VECTOR.validate_python(vector, strict=True))
    return profile


def indexed_source_id(tenant: str, record_id: object) -> str:
    """Bind the indexed source to its admission independently of encoder choice."""
    from galadril_ontology import active_gol_lease, scoped_instance_id

    lease = active_gol_lease()
    if (
        lease is None
        or lease.tenant_id != tenant
        or not isinstance(record_id, str)
        or not record_id.strip()
        or len(record_id) > 252
    ):
        raise GolDenied("Missing admitted indexing source")
    digest = hashlib.sha256(orjson.dumps((tenant, record_id))).hexdigest()
    return scoped_instance_id(f"indexed_source_{digest}")


def _prepare_resolution_inputs(
    inference_results: Sequence[Mapping[str, object]],
    tenant_ids: Sequence[str],
    records: Sequence[Mapping[str, object]] | None,
    modality: str,
) -> tuple[list[list[dict[str, object]]], list[_PendingResolution]]:
    """Validate aligned evidence and prepare owned inputs before lookup."""
    record_count = len(inference_results)
    if record_count != len(tenant_ids) or (
        records is not None and len(records) != record_count
    ):
        raise TenantIsolationError("identity batch evidence is misaligned")
    try:
        tenants = tuple(normalize_tenant_id(tenant) for tenant in tenant_ids)
    except ValueError:
        raise TenantIsolationError("identity batch tenant is invalid") from None

    resolved_batch: list[list[dict[str, object]]] = []
    pending_resolutions: list[_PendingResolution] = []

    aligned_records: Iterable[Mapping[str, object]] = (
        records if records is not None else repeat({}, record_count)
    )
    for inference_data, tenant_id, record in zip(
        inference_results, tenants, aligned_records, strict=True
    ):
        if "tenant_id" in record:
            try:
                declared_tenant = normalize_tenant_id(record["tenant_id"])
            except ValueError:
                raise TenantIsolationError(
                    "identity record tenant is invalid"
                ) from None
            if declared_tenant != tenant_id:
                raise TenantIsolationError(
                    "identity record tenant conflicts with its batch tenant"
                )

        if not inference_data or inference_data.get("error"):
            resolved_batch.append([])
            continue

        prediction = inference_data.get("prediction")
        raw_model_name = inference_data.get("model_name")
        model_name = (
            raw_model_name if isinstance(raw_model_name, str) else modality
        )
        items = extract_embedding_items(prediction, model_name)
        if "embedding_profile" in inference_data and len(items) != 1:
            raise ValueError("Invalid profiled inference count")
        defaults = tuple(
            (key, inference_data.get(key))
            for key in ("raw_modality", "model_version", "confidence")
        )

        for ordinal, item in enumerate(items):
            if "embedding_profile" in item:
                raise ValueError("Untrusted embedding profile")
            profile = _profile(inference_data, item["embedding"])
            for key, value in defaults:
                if value is not None:
                    item.setdefault(key, value)

            item_modality = normalize_embedding_modality(
                item.get("model_name") or item.get("modality") or modality
            )
            item["model_name"] = item_modality
            item.setdefault("modality", item_modality)
            if profile is not None:
                # An index encoder need not be a valid query encoder.
                # Index the admitted source without inferring an identity.
                item.update(profile.fields())
                item["resolved_entity_id"] = indexed_source_id(
                    tenant_id, record.get("record_id")
                )
                item["is_unknown"] = False
                item["resolution_action"] = "index_source"
                continue
            pending_resolutions.append(
                _PendingResolution(
                    item, tenant_id, item_modality, record, ordinal
                )
            )

        resolved_batch.append(items)
    return resolved_batch, pending_resolutions


def _pipeline_probability(item: dict[str, object]) -> float:
    """Extracts a finite calibrated probability from model output."""
    for key in ("match_probability", "probability", "confidence"):
        value = item.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        probability = float(value)
        if not 0.0 <= probability <= 1.0:
            raise ValueError(f"{key} must be a probability within [0.0, 1.0]")
        return probability
    return 0.5


def _spatial_evidence(value: object) -> SpatialEvidence | None:
    """Parses canonical spatial JSON into fixed-size resolver evidence."""
    if not isinstance(value, dict):
        return None
    fields = cast(dict[object, object], value)
    latitude = fields.get("latitude")
    longitude = fields.get("longitude")
    accuracy = fields.get("accuracy_meters", 0.0)
    if not isinstance(latitude, (int, float)) or not isinstance(
        longitude, (int, float)
    ):
        return None
    if not isinstance(accuracy, (int, float)):
        accuracy = 0.0
    return SpatialEvidence(float(latitude), float(longitude), float(accuracy))


def _candidate_spatial(candidate: IdentityCandidate) -> SpatialEvidence | None:
    """Return candidate location only when both PostGIS coordinates exist."""
    latitude = candidate.latitude
    longitude = candidate.longitude
    if latitude is None or longitude is None:
        return None
    return SpatialEvidence(latitude, longitude, candidate.accuracy_meters)


def _event_time_micros(value: object) -> int:
    """Converts canonical event time to LI-ESKG microseconds."""
    if isinstance(value, datetime):
        timestamp = value
    elif isinstance(value, str):
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    elif isinstance(value, (int, float)):
        return int(float(value) * 1_000.0)
    else:
        timestamp = datetime.now(UTC)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=UTC)
    return int(timestamp.timestamp() * 1_000_000.0)


def _event_datetime(value: object) -> datetime:
    """Returns a timezone-aware datetime for PostgreSQL event persistence."""
    if isinstance(value, datetime):
        timestamp = value
    elif isinstance(value, str):
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    elif isinstance(value, (int, float)):
        timestamp = datetime.fromtimestamp(float(value) / 1000.0, tz=UTC)
    else:
        timestamp = datetime.now(UTC)
    return (
        timestamp
        if timestamp.tzinfo is not None
        else timestamp.replace(tzinfo=UTC)
    )


def _fallback_entity_id(
    tenant_id: str, record_id: str, modality: str, ordinal: int
) -> str:
    """Creates a replay-stable ID only when LI-ESKG is explicitly disabled."""
    digest = hashlib.blake2b(digest_size=16, person=b"gala-legacy-id")
    digest.update(tenant_id.encode())
    digest.update(record_id.encode())
    digest.update(modality.encode())
    digest.update(ordinal.to_bytes(4, "big"))
    return f"legacy_{digest.hexdigest()}"


async def _upsert_identity_link(
    conn: AsyncConnection[TupleRow],
    *,
    tenant_id: str,
    entity_id: str,
    licorne_identity_id: int,
    licorne_version: int,
) -> None:
    """Persists a bijective identity link and rejects remapping attempts."""
    cursor = await conn.execute(
        """
        INSERT INTO identity_links (
            tenant_id, entity_id, licorne_identity_id,
            licorne_version, created_at, updated_at
        ) VALUES (%s, %s, %s, %s, NOW(), NOW())
        ON CONFLICT (tenant_id, entity_id) DO UPDATE
        SET licorne_version = GREATEST(
                identity_links.licorne_version,
                EXCLUDED.licorne_version
            ),
            updated_at = NOW()
        WHERE identity_links.licorne_identity_id = EXCLUDED.licorne_identity_id
        RETURNING licorne_identity_id
        """,
        (tenant_id, entity_id, licorne_identity_id, licorne_version),
    )
    row = cast(tuple[int] | None, await cursor.fetchone())
    if row is None or row[0] != licorne_identity_id:
        raise RuntimeError(
            "PostgreSQL entity is already linked to a different LI-ESKG identity"
        )


class _IntakeRelationship(BaseModel):
    """Parse the transport shape before resolving tenant-scoped references."""

    resource: str = Field(
        validation_alias=AliasChoices("resource", "object"), min_length=1
    )
    relation: Literal["parent", "owner", "reader", "processor"] = Field(
        validation_alias=AliasChoices("relation", "permission")
    )
    subject: str = Field(
        validation_alias=AliasChoices("subject", "principal", "user"),
        min_length=1,
    )
    source_principal: str | None = None


class _IntakeAuthorization(BaseModel):
    tuples: list[_IntakeRelationship] = Field(default_factory=list)
    requested_resource: str | None = None


class _OutboxRelationship(TypedDict):
    tenant_id: str
    resource: str
    relation: str
    subject: str
    source_principal: NotRequired[str]


@dataclass(slots=True)
class _ObservationRelationships:
    """A source binding and the pending writes owned by its observation."""

    source: str
    tuples: list[_OutboxRelationship]


def _partition_relationships(
    tenant: str, admitted_source: str | None
) -> _ObservationRelationships:
    """Derive event links from the active lease without replaying raw grants."""
    if admitted_source is None:
        raise GolDenied("Partition events require GOL admission")
    prefix = f"raw:{tenant}/"
    if (
        not admitted_source.startswith(prefix)
        or admitted_source == prefix
        or "#" in admitted_source
    ):
        raise TenantIsolationError("Partition source outside the tenant")
    return _ObservationRelationships(admitted_source, [])


def _prepare_observation_relationships(
    payload: dict[str, object] | None, tenant: str, admitted_source: str | None
) -> _ObservationRelationships | None:
    """Bind Intake relationships to the observation's requested source.

    Validate the tenant and exact resource before acquiring a GOL permit or
    opening a PostgreSQL connection.
    """
    raw_authz = payload.get("authz") if payload is not None else None
    if raw_authz is None:
        return None

    try:
        authz = _IntakeAuthorization.model_validate(raw_authz, strict=True)
    except ValidationError:
        raise TenantIsolationError(
            "invalid Intake authorization payload"
        ) from None
    if not authz.tuples:
        return None

    prefix = f"raw:{tenant}/"
    source = authz.requested_resource
    if source is None or not source.startswith(prefix) or source == prefix:
        raise TenantIsolationError(
            "derived relationship source is not tenant scoped"
        )

    if admitted_source is None:
        raise GolDenied("ESKG processing requires GOL admission")
    if source != admitted_source:
        raise TenantIsolationError(
            "derived relationship source does not match GOL admission"
        )

    return _ObservationRelationships(
        source,
        [
            _bind_intake_relationship(item, tenant, source)
            for item in authz.tuples
        ],
    )


def _bind_intake_relationship(
    relationship: _IntakeRelationship, tenant: str, source_resource: str
) -> _OutboxRelationship:
    """Keep every raw grant on the exact tenant-validated source."""
    if relationship.resource != source_resource:
        raise TenantIsolationError(
            "authorization relationship does not match the observation source"
        )

    subject = relationship.subject
    subject_type, _, subject_id = subject.partition(":")
    if not subject_type or not subject_id:
        raise TenantIsolationError("authorization subject is incomplete")

    relation = relationship.relation
    if relation == "parent" and subject != f"tenant:{tenant}":
        raise TenantIsolationError(
            "authorization parent crosses tenant boundary"
        )
    if relation in {"owner", "reader"} and subject_type not in {
        "user",
        "role",
        "group",
    }:
        raise TenantIsolationError("authorization grant subject is invalid")

    result: _OutboxRelationship = {
        "tenant_id": tenant,
        "resource": source_resource,
        "relation": relation,
        "subject": subject,
    }
    if relationship.source_principal:
        result["source_principal"] = relationship.source_principal
    return result


@dataclass(slots=True)
class _SinkEntity:
    vertex: GraphVertex
    effect_index: int
    edge: GraphEdge
    state: EntityStateRecord
    embedding: EntityEmbedding | None
    licorne_identity_id: int | None
    licorne_version: int


@dataclass(slots=True)
class _SinkObservation:
    event: EventRecord
    effect_index: int
    record_id: str
    relationships: _ObservationRelationships | None
    entities: list[_SinkEntity]


async def _write_observation_outbox(
    conn: AsyncConnection[TupleRow], observation: _SinkObservation
) -> None:
    """Replace source grants and preserve pending links admitted for that source."""
    relationships = observation.relationships
    if relationships is None:
        return

    tenant = observation.event.tenant_id
    tenant_subject = f"tenant:{tenant}"
    entity_ids = dict.fromkeys(
        entry.vertex.vertex_id for entry in observation.entities
    )
    resources = (
        f"event:{tenant}/{observation.event.event_id}",
        *(f"entity_state:{tenant}/{entity_id}" for entity_id in entity_ids),
    )
    tuples = relationships.tuples
    for resource in resources:
        tuples.extend(
            (
                {
                    "tenant_id": tenant,
                    "resource": resource,
                    "relation": "parent",
                    "subject": tenant_subject,
                },
                {
                    "tenant_id": tenant,
                    "resource": resource,
                    "relation": "source",
                    "subject": relationships.source,
                },
            )
        )

    await conn.execute(
        """
        INSERT INTO authz_outbox (
            tenant_id, object_id, tuples_json, attempts,
            next_retry_at, created_at, updated_at
        ) VALUES (%s, %s, %s, 0, NOW(), NOW(), NOW())
        ON CONFLICT (tenant_id, object_id) DO UPDATE
        SET tuples_json = (
            WITH incoming AS MATERIALIZED (
                SELECT value, position
                FROM jsonb_array_elements(EXCLUDED.tuples_json) WITH ORDINALITY
                     AS incoming_tuple(value, position)
            ), source AS (
                SELECT DISTINCT value->>'subject' AS subject FROM incoming
                WHERE value->>'relation' = 'source'
                  AND starts_with(value->>'resource', 'event:' || EXCLUDED.tenant_id || '/')
            ), pending_entities AS (
                SELECT pending.value->>'resource' AS resource, source.subject
                FROM jsonb_array_elements(authz_outbox.tuples_json) AS pending
                CROSS JOIN source
                WHERE pending.value->>'tenant_id' = EXCLUDED.tenant_id
                  AND starts_with(pending.value->>'resource', 'entity_state:' || EXCLUDED.tenant_id || '/')
                  AND (
                    (pending.value->>'relation' = 'source' AND pending.value->>'subject' = source.subject)
                    OR
                    (pending.value->>'relation' = 'parent' AND pending.value->>'subject' = 'tenant:' || EXCLUDED.tenant_id)
                  )
                  AND NOT EXISTS (
                    SELECT 1 FROM incoming
                    WHERE incoming.value->>'resource' = pending.value->>'resource'
                  )
                GROUP BY pending.value->>'resource', source.subject
                HAVING count(DISTINCT pending.value->>'relation') = 2
            )
            SELECT jsonb_agg(relationship.value ORDER BY relationship.position, relationship.value)
            FROM (
                SELECT value, position FROM incoming
                UNION ALL
                SELECT jsonb_build_object(
                    'tenant_id', EXCLUDED.tenant_id,
                    'resource', pending_entities.resource,
                    'relation', link.relation,
                    'subject', link.subject
                ), NULL::bigint
                FROM pending_entities
                CROSS JOIN LATERAL (
                    VALUES ('source', pending_entities.subject),
                           ('parent', 'tenant:' || EXCLUDED.tenant_id)
                ) AS link(relation, subject)
            ) AS relationship
        ), updated_at = NOW()
        """,
        (tenant, observation.record_id, orjson.dumps(tuples).decode("utf-8")),
    )


@dataclass(frozen=True, slots=True)
class _SinkEntityProjection:
    """Defaults and GOL selectors for the entity side of each observation."""

    entity_type: str
    modality: str
    edge_type: str
    state_type: str
    vector_dimensions: int
    entity_target: str
    edge_target: str | None
    state_target: str | None
    embedding_target: str | None


def _parse_identity_link(
    identity: object, version: object
) -> tuple[int | None, int]:
    """Validate LI-ESKG link values against PostgreSQL's bigint range.

    An absent identity produces no link. Text versions are accepted for older
    observation payloads, and an absent version defaults to zero.

    Raises:
        ValueError: The identity or its version cannot represent a stored link.
    """
    if identity is None:
        return None, 0
    if (
        isinstance(identity, bool)
        or not isinstance(identity, int)
        or not 0 <= identity < 1 << 63
    ):
        raise ValueError("Invalid LI-ESKG identity identifier")

    if version is None:
        return identity, 0
    if isinstance(version, str):
        try:
            version = int(version)
        except ValueError:
            raise ValueError("Invalid LI-ESKG identity version") from None
    if (
        isinstance(version, bool)
        or not isinstance(version, int)
        or not 0 <= version < 1 << 63
    ):
        raise ValueError("Invalid LI-ESKG identity version")

    return identity, version


def _prepare_sink_entity(
    item: dict[str, object],
    event: EventRecord,
    ordinal: int,
    projection: _SinkEntityProjection,
    effects: list[GolEffect],
) -> _SinkEntity | None:
    """Project one resolved entity and reserve its positions in the effect batch.

    Returns:
        The storage inputs for the resolved entity, or None without a resolved ID.

    Raises:
        GolDenied: A mandatory GOL selector or entity proposal is unavailable.
        ValueError: The native identity or its version cannot be persisted.
    """
    entity_id = item.get("resolved_entity_id")
    if not isinstance(entity_id, str) or not entity_id:
        return None
    raw_embedding = item.get("embedding")
    effect_count = 3 + int(raw_embedding is not None)
    if len(effects) + effect_count > _MAX_SINK_EFFECTS:
        raise GolDenied("ESKG effect budget exceeded")
    if not projection.edge_target or not projection.state_target:
        raise GolDenied("ESKG writes require edge and state GOL targets")
    target = item.get("gol_symbol_key") or projection.entity_target
    if not isinstance(target, str):
        raise GolDenied("ESKG classification unavailable")
    try:
        value = _GOL_VALUE.validate_python(item.get("gol_value"), strict=True)
    except ValidationError:
        raise GolDenied("ESKG business proposal unavailable") from None
    tenant = event.tenant_id
    event_id = event.event_id
    observed_modality = item.get("modality")
    graph_modality = observed_modality or projection.modality
    raw_modality = item.get("raw_modality")
    resolution_probability = item.get("resolution_probability")
    raw_version = item.get("licorne_version")
    identity, identity_version = _parse_identity_link(
        item.get("licorne_identity_id"), raw_version
    )

    vertex = GraphVertex(
        vertex_id=entity_id,
        label=GraphNodeKind.ENTITY,
        tenant_id=tenant,
        ontology_ref=resolve_gol_reference(
            target, tenant, GraphNodeKind.ENTITY
        ),
        properties=_GOL_VALUE.validate_python(
            {
                "gol_value": value,
                "observed_type": item.get("entity_type")
                or item.get("label_type")
                or projection.entity_type,
                "is_unknown": item.get("is_unknown", True),
                "modality": graph_modality,
                "raw_modality": raw_modality,
                "label": item.get("label"),
                "licorne_identity_id": identity,
                "resolution_probability": resolution_probability,
            }
        ),
    )
    edge = GraphEdge(
        entity_id,
        event_id,
        str(item.get("edge_type") or projection.edge_type),
        tenant,
        _GOL_VALUE.validate_python(
            {
                "modality": graph_modality,
                "raw_modality": raw_modality,
                "confidence": item.get("confidence"),
                "resolution_probability": resolution_probability,
                "licorne_decision_id": item.get("licorne_decision_id"),
            }
        ),
    )
    modality_key = normalize_embedding_modality(
        observed_modality or item.get("model_name") or projection.modality
    )
    profile = _profile(item, raw_embedding)
    if profile and projection.vector_dimensions != 1024:
        raise ValueError("Incompatible profiled embedding storage")
    model_name = profile.model_name if profile else modality_key
    state_name = str(item.get("state_type") or projection.state_type)
    state_record = EntityStateRecord(
        entity_id,
        event_id,
        state_name,
        build_state_value(
            item,
            modality=modality_key,
            model_name=model_name,
            event_id=event_id,
        ),
        event.timestamp,
        tenant,
    )
    vector = pad_embedding_if_needed(
        raw_embedding, expected_dim=projection.vector_dimensions
    )
    embedding = None
    effect_index = len(effects)
    effects.extend(
        (
            GolEffect(
                operation="write",
                target=target,
                destination="eskg",
                purpose="persistence",
                instanceId=entity_id,
                proposal=value,
            ),
            GraphStore.edge_write_effect(edge, projection.edge_target),
            GraphStore.state_write_effect(
                state_record, projection.state_target
            ),
        )
    )
    if vector is not None:
        if projection.embedding_target is None:
            raise GolDenied("ESKG writes require an embedding GOL target")
        # Ordinals are local to a single inference result. Distinct fan-out
        # projections for the same event must not overwrite one another.
        identity_parts = (
            event_id,
            entity_id,
            ordinal,
            modality_key,
            state_name,
            item.get("model_name"),
            item.get("model_version"),
            projection.embedding_target,
        )
        embedding_id = (
            hashlib.sha256(orjson.dumps(identity_parts)).hexdigest()
            if profile is None
            else VectorStore.profiled_id(
                event_id,
                entity_id,
                profile.embedding_profile,
                projection.embedding_target,
            )
        )
        embedding = EntityEmbedding(
            embedding_id=embedding_id,
            provenance=profile,
            modality=modality_key,
            vector=vector,
            tenant_id=tenant,
            metadata=_GOL_VALUE.validate_python(
                {
                    "event_id": event_id,
                    "timestamp": event.timestamp.isoformat(),
                    "state_type": state_name,
                    "entity_type": item.get("entity_type")
                    or projection.entity_type,
                    "raw_modality": raw_modality,
                    "model_name": model_name,
                    "model_version": item.get("model_version"),
                    "licorne_identity_id": identity,
                    "licorne_version": raw_version,
                }
            ),
        )
        effects.append(
            VectorStore.embedding_write_effect(
                embedding, entity_id, projection.embedding_target
            )
        )
    return _SinkEntity(
        vertex,
        effect_index,
        edge,
        state_record,
        embedding,
        identity,
        identity_version,
    )


class _SinkObservationInput(NamedTuple):
    """Align the public batch arrays before projecting storage effects."""

    batch: list[dict[str, object]]
    record_id: str
    source: str
    event_type: str
    raw_payload: dict[str, object] | None
    event_time: datetime | str | int | float | None
    spatial: dict[str, object] | None
    event_value: dict[str, JsonValue]


def _prepare_sink_observation(
    row: _SinkObservationInput,
    *,
    tenant: str,
    admitted_source: str | None,
    event_target: str,
    entity_projection: _SinkEntityProjection,
    effects: list[GolEffect],
) -> _SinkObservation:
    """Project one source observation and reserve its ordered effect receipts."""
    from galadril_ontology import scoped_instance_id

    if len(effects) == _MAX_SINK_EFFECTS:
        raise GolDenied("ESKG effect budget exceeded")
    relationships = (
        _prepare_observation_relationships(
            row.raw_payload, tenant, admitted_source
        )
        if row.batch
        else _partition_relationships(tenant, admitted_source)
    )
    parsed_spatial = _spatial_evidence(row.spatial)
    if any("embedding_profile" in item for item in row.batch) and (
        len(row.batch) != 1
        or not row.record_id
        or not isinstance(row.event_time, (datetime, str, int, float))
        or isinstance(row.event_time, bool)
    ):
        raise ValueError(
            "A profiled observation requires one entity and a stable event time"
        )
    event_id = scoped_instance_id(f"evt_{row.record_id}")
    event = EventRecord(
        event_id=event_id,
        tenant_id=tenant,
        event_type=EventType.from_str(row.event_type)
        if row.event_type
        else EventType.OBSERVATION,
        properties=_GOL_VALUE.validate_python(
            {
                "document_evidence": document_evidence(row.raw_payload),
                "source_metadata": source_metadata(row.raw_payload),
                "gol_symbol_key": event_target,
                "gol_value": row.event_value,
                "source": row.source or "unknown",
                "record_id": row.record_id,
                "modality": entity_projection.modality,
                "h3_cell": next(
                    (
                        item["h3_cell"]
                        for item in row.batch
                        if item.get("h3_cell") is not None
                    ),
                    None,
                ),
            }
        ),
        timestamp=_event_datetime(row.event_time),
        location_coords=[parsed_spatial.latitude, parsed_spatial.longitude]
        if parsed_spatial
        else None,
        ontology_ref=resolve_gol_reference(
            event_target, tenant, GraphNodeKind.EVENT
        ),
    )
    if event.ontology_ref is not None:
        event.properties["ontology_id"] = event.ontology_ref.ontology_id
    observation = _SinkObservation(
        event, len(effects), row.record_id, relationships, []
    )
    effects.append(
        GolEffect(
            operation="write",
            target=event_target,
            destination="eskg",
            purpose="persistence",
            instanceId=event_id,
            proposal=row.event_value,
        )
    )
    for ordinal, item in enumerate(row.batch):
        entry = _prepare_sink_entity(
            item, event, ordinal, entity_projection, effects
        )
        if entry is not None:
            observation.entities.append(entry)
    return observation


async def _write_authorized_observations(
    stores: PostgresStores,
    *,
    tenant_id: str,
    observations: Sequence[_SinkObservation],
    effects: Sequence[GolEffect],
    receipts: Sequence[str],
    edge_target: str | None,
    state_target: str | None,
    embedding_target: str | None,
    execution_fence: ExecutionFence | None,
    effect_deadline: float | None,
) -> None:
    """Persist the authorized write plan in one tenant transaction.

    The caller retains the effect scope until the transaction exits. Receipts
    must match the effect order recorded in the prepared observations.

    Raises:
        GolDenied: A resolved entity is missing its authorized proposal.
    """
    pg_client, vector_store, graph_store = stores
    states: list[EntityStateRecord] = []
    business_values: list[tuple[dict[str, JsonValue], str]] = []
    embeddings: list[tuple[EntityEmbedding, str]] = []
    connection = (
        pg_client.tenant_connection(tenant_id)
        if execution_fence is None
        else pg_client.tenant_connection(
            tenant_id,
            execution_fence=execution_fence,
            effect_deadline=effect_deadline,
        )
    )
    async with connection as conn, conn.transaction():
        profiled_only = True
        for observation in observations:
            event = observation.event
            entry = (
                observation.entities[0]
                if len(observation.entities) == 1
                else None
            )
            if (
                entry is not None
                and entry.embedding is not None
                and entry.embedding.provenance is not None
            ):
                inserted = await vector_store.insert_profiled_observation(
                    conn,
                    entry.embedding,
                    entry.vertex.vertex_id,
                    effects[observation.effect_index : entry.effect_index + 4],
                    tenant_id=tenant_id,
                )
                if not inserted:
                    continue
            else:
                profiled_only = False
            event.properties["gol_receipt"] = receipts[observation.effect_index]
            await graph_store.insert_event_on_connection(conn, event)
            await _write_observation_outbox(conn, observation)
            for entry in observation.entities:
                vertex = entry.vertex
                receipt = receipts[entry.effect_index]
                value = effects[entry.effect_index].proposal
                if value is None:
                    raise GolDenied("GOL entity provenance unavailable")
                vertex.properties["gol_receipt"] = receipt
                await graph_store.ensure_vertex_on_connection(conn, vertex)
                if entry.licorne_identity_id is not None:
                    await _upsert_identity_link(
                        conn,
                        tenant_id=tenant_id,
                        entity_id=vertex.vertex_id,
                        licorne_identity_id=entry.licorne_identity_id,
                        licorne_version=entry.licorne_version,
                    )
                await graph_store.create_edge_on_connection(
                    conn, entry.edge, gol_target=edge_target
                )
                states.append(entry.state)
                business_values.append((value, receipt))
                if (
                    entry.embedding is not None
                    and entry.embedding.provenance is None
                ):
                    embeddings.append((entry.embedding, vertex.vertex_id))
        await graph_store.insert_entity_states_batch_on_connection(
            conn,
            states,
            expected_tenant_id=tenant_id,
            gol_target=state_target,
            preserve_observation=profiled_only,
            business_values=business_values,
        )
        await vector_store.store_embeddings_batch_on_connection(
            conn,
            embeddings,
            expected_tenant_id=tenant_id,
            gol_target=embedding_target,
        )


async def sink_to_db_batch(
    *,
    state: PostgresRuntimeState,
    postgres_config: PostgresConnectorConfig,
    resolved_items: list[list[dict[str, object]]],
    record_ids: list[str],
    sources: list[str],
    tenant_ids: list[str],
    event_types: list[str],
    raw_payloads: list[dict[str, object] | None],
    event_times: list[datetime | str | int | float | None] | None = None,
    spatials: list[dict[str, object] | None] | None = None,
    entity_type: str,
    modality: str,
    edge_type: str,
    state_type: str,
    gol_symbol_key: str | None = None,
    gol_event_symbol_key: str | None = None,
    gol_edge_symbol_key: str | None = None,
    gol_entity_state_symbol_key: str | None = None,
    gol_embedding_symbol_key: str | None = None,
    event_values: list[dict[str, JsonValue]] | None = None,
    event_only: bool = False,
    execution_fence: ExecutionFence | None = None,
) -> list[bool]:
    """Persist a single tenant's resolved observations under GOL write permits.

    Resolve every observation and validate the effect receipts before opening
    the write transaction. Commit the graph, vector, and outbox changes
    together.

    Args:
        state: Actor-owned PostgreSQL pool and stores.
        postgres_config: Connection settings used when opening the stores.
        resolved_items: Resolved entities grouped by source observation.
        event_only: Persist a signed observation without entity resolution.
        record_ids: Source record IDs aligned with the observation groups.
        sources: Source labels aligned with the observations.
        tenant_ids: Tenant IDs aligned with the observations.
        event_types: Source event categories.
        raw_payloads: Original payloads carrying source metadata and relationships.
        event_times: Optional observed timestamps, one per source record.
        spatials: Optional WGS84 observations, one per source record.
        entity_type: Fallback classification for resolved entities.
        modality: Default embedding modality.
        edge_type: Default structural link from an entity to its event.
        state_type: Default category for the resulting entity state.
        gol_symbol_key: Default entity selector in the admitted generation.
        gol_event_symbol_key: Selector classifying the structural event.
        gol_edge_symbol_key: Selector for the structural relationship.
        gol_entity_state_symbol_key: Selector for the persisted state.
        gol_embedding_symbol_key: Selector for the persisted vector.
        event_values: Business values included in each event proposal.
        execution_fence: Rust claim verified in the graph and outbox transaction.

    Returns:
        Success flags in source record order.

    Raises:
        TenantIsolationError: The observations are misaligned, span tenants,
            or carry an Intake relationship for another source.
        GolDenied: An admission, selector, proposal, or write receipt is missing.
        ValueError: An observation carries an invalid LI-ESKG identity link.
        TimeoutError: The native sink exceeded its protected effect budget.
    """
    aligned_lengths = {
        len(resolved_items),
        len(record_ids),
        len(sources),
        len(tenant_ids),
        len(event_types),
        len(raw_payloads),
    }
    if event_times is not None:
        aligned_lengths.add(len(event_times))
    if spatials is not None:
        aligned_lengths.add(len(spatials))
    if len(aligned_lengths) != 1:
        raise TenantIsolationError("sink batch security arrays are misaligned")
    normalized_tenants = tuple(
        normalize_tenant_id(value) for value in tenant_ids
    )
    if not normalized_tenants:
        return []
    if len(set(normalized_tenants)) != 1:
        raise TenantIsolationError("cross-tenant sink batches are forbidden")
    batch_tenant_id = normalized_tenants[0]

    from galadril_ontology import (
        active_gol_lease,
        active_gol_source_object_id,
        protected_gol_effects,
    )

    if not gol_symbol_key or not gol_event_symbol_key:
        raise GolDenied(
            "ESKG writes require explicit entity and event GOL targets"
        )
    if event_values is None or len(event_values) != len(resolved_items):
        raise GolDenied("ESKG writes require aligned GOL event proposals")
    try:
        event_values = [
            _GOL_VALUE.validate_python(value, strict=True)
            for value in event_values
        ]
    except ValidationError:
        raise GolDenied("ESKG event proposal unavailable") from None
    entity_projection = _SinkEntityProjection(
        entity_type=entity_type,
        modality=modality,
        edge_type=edge_type,
        state_type=state_type,
        vector_dimensions=vector_dimensions(postgres_config),
        entity_target=gol_symbol_key,
        edge_target=gol_edge_symbol_key,
        state_target=gol_entity_state_symbol_key,
        embedding_target=gol_embedding_symbol_key,
    )
    effects: list[GolEffect] = []
    observations: list[_SinkObservation] = []
    aligned_event_times = (
        event_times
        if event_times is not None
        else repeat(None, len(resolved_items))
    )
    aligned_spatials = (
        spatials if spatials is not None else repeat(None, len(resolved_items))
    )
    admitted_source = active_gol_source_object_id()
    for fields in zip(
        resolved_items,
        record_ids,
        sources,
        event_types,
        raw_payloads,
        aligned_event_times,
        aligned_spatials,
        event_values,
        strict=True,
    ):
        observation = _SinkObservationInput(*fields)
        if event_only and observation.batch:
            raise GolDenied("Unexpected event entities")
        if not observation.batch and not event_only:
            continue
        observations.append(
            _prepare_sink_observation(
                observation,
                tenant=batch_tenant_id,
                admitted_source=admitted_source,
                event_target=gol_event_symbol_key,
                entity_projection=entity_projection,
                effects=effects,
            )
        )

    if not effects:
        lease = active_gol_lease()
        if lease is None or lease.tenant_id != batch_tenant_id:
            raise GolDenied("ESKG processing requires GOL admission")
        return [True] * len(resolved_items)
    effect_deadline = (
        asyncio.get_running_loop().time() + _FENCED_SINK_EFFECT_SECONDS
        if execution_fence is not None
        else None
    )
    async with (
        asyncio.timeout_at(effect_deadline),
        protected_gol_effects(effects, tenant_id=batch_tenant_id) as issued,
    ):
        if len(issued) != len(effects) or any(
            not receipt for receipt in issued
        ):
            raise GolDenied("GOL effect receipt unavailable")
        await _write_authorized_observations(
            await get_pg_stores(postgres_config, state),
            tenant_id=batch_tenant_id,
            observations=observations,
            effects=effects,
            receipts=cast("tuple[str, ...]", issued),
            edge_target=gol_edge_symbol_key,
            state_target=gol_entity_state_symbol_key,
            embedding_target=gol_embedding_symbol_key,
            execution_fence=execution_fence,
            effect_deadline=effect_deadline,
        )
    return [True] * len(resolved_items)
