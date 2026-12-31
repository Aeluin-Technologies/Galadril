"""Vision adapter for time-windowed Amarth inference over ESKG observations."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import (
    AsyncGenerator,
    Callable,
    Iterable,
    Mapping,
    Sequence,
)
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from math import isfinite
from typing import (
    TYPE_CHECKING,
    Literal,
    SupportsFloat,
    SupportsIndex,
    cast,
)

import orjson
from amarth.dossier import source_digest
from amarth.observations import (
    CausalLink,
    GraphRelationshipObservation,
    Observation,
    ObservationWindow,
)
from amarth.router import AmarthRouter, AnalysisResult
from amarth.study import Investigation, Report, investigate, method_identity
from galadril_ontology import (
    GolDenied,
    GolEffect,
    active_gol_lease,
    make_gol_state_effect,
    protected_gol_effects,
    protected_gol_state_effect,
    read_partition_result,
    scoped_instance_id,
)
from galadril_pipeline.embedding_profiles import EmbeddingProfile
from galadril_vision.causal.partition import (
    PartitionInput,
    check_grid,
    project_result,
)
from galadril_vision.causal.study_evidence import (
    CausalJobError,
    Predecessor,
    study_summary,
)
from galadril_vision.common.types import normalize_tenant_id
from galadril_vision.connectors.postgres.client import PostgresClient
from galadril_vision.connectors.postgres.fence import (
    ExecutionFence,
    ExecutionFenceLost,
)
from galadril_vision.connectors.postgres.graph import GraphStore
from galadril_vision.connectors.postgres.vector import (
    INDEXED_OBSERVATIONS,
    indexed_observation_parameters,
)
from pydantic import JsonValue, TypeAdapter, ValidationError

if TYPE_CHECKING:
    from psycopg import AsyncConnection
    from psycopg.rows import TupleRow

# Keep the entire commit inside Gateway's 30-second effect permit.
_EFFECT_BUDGET_SECONDS = 20.0
_MAX_GOL_EFFECTS = 64
_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])
_STATE_SCOPE = (
    "tenant_id",
    "entity_id",
    "event_id",
    "state_type",
)
_STATE_FEATURES = ("event_time", "confidence", "scalar_names", "scalar_values")
_ESTIMATE_COLUMNS = (
    ("effect_sizes", "effect_size"),
    ("confidence_scores", "confidence_score"),
    ("lag_seconds", "time_lag_seconds"),
    ("p_values", "p_value"),
    ("q_values", "q_value"),
    ("stabilities", "stability"),
    ("counterfactual_flags", "supports_counterfactual"),
)


@dataclass(frozen=True, slots=True)
class CausalSliceSpec:
    """Bounds one tenant-isolated ESKG observation slice."""

    target: str
    lookback: timedelta
    bucket: str
    max_events: int
    max_states: int
    k_min: int
    k_max: int
    max_vertices: int
    include_presence_links: bool
    partition_input: PartitionInput | None = None
    investigation: Investigation | None = None


_ALLOWED_ESKG_RELATIONSHIPS: tuple[str, ...] = (
    "TRIGGERS",
    "LEADS_TO",
    "EVOLUTION",
    "CONTAIN",
    "INFLUENCE",
    "OCCUR",
    "DERIVED_FROM",
    "MENTIONS",
    "DESCRIBES",
)

_PRESENCE_PIVOT_RELATIONSHIPS: tuple[str, ...] = (
    "APPEARS_IN",
    "PARTICIPATED_IN",
    "DERIVED_FROM",
    "MENTIONS",
)

_SIMPLE_PROPERTY_TYPES = (str, float, int, bool, type(None))


def _parse_lookback(value: str | None) -> timedelta:
    """Parses a bounded causal lookback without accepting ambiguous units."""
    if not value:
        return timedelta(days=7)
    normalized = value.strip().lower()
    units = {
        "s": timedelta(seconds=1),
        "m": timedelta(minutes=1),
        "h": timedelta(hours=1),
        "d": timedelta(days=1),
    }
    unit = units.get(normalized[-1:])
    if unit is None:
        raise ValueError(f"Unsupported lookback format: '{value}'")
    amount = int(normalized[:-1])
    if amount <= 0:
        raise ValueError("lookback amount must be positive")
    return unit * amount


def _bucket_timedelta(value: str | None) -> timedelta:
    """Converts a compact bucket into an exact observation cadence."""
    if not value:
        return timedelta(hours=1)
    normalized = value.strip().lower()
    aliases = {
        "second": "s",
        "seconds": "s",
        "minute": "m",
        "minutes": "m",
        "hour": "h",
        "hours": "h",
        "day": "d",
        "days": "d",
    }
    parts = normalized.split()
    if len(parts) == 2 and parts[1] in aliases:
        normalized = f"{parts[0]}{aliases[parts[1]]}"
    return _parse_lookback(normalized)


def _selection_cache_fields(
    spec: CausalSliceSpec,
    *,
    standalone: bool,
    entities: int,
    events: int,
    relationships: int,
) -> dict[str, object]:
    """Bind the traversal policy and summary counts without rewriting past keys."""
    counts: dict[str, object] = {
        "entity_scope_size": entities,
        "event_scope_size": events,
    }
    if not standalone and spec.k_max > 0:
        return {
            **counts,
            "graph_selection": "event-cut/v1",
            "relationship_count": relationships,
        }
    return counts if spec.investigation is None else {}


def _make_cache_key(payload: Mapping[str, object]) -> str:
    """Creates a deterministic inference identity for idempotent graph writes."""
    raw = orjson.dumps(payload, option=orjson.OPT_SORT_KEYS)
    return hashlib.sha256(raw).hexdigest()


def _relationship_digest(edge: GraphRelationshipObservation) -> bytes:
    """Commit to one admitted occurrence, including its evidence revision."""
    try:
        encoded = orjson.dumps(
            (
                edge.source_node_id,
                edge.target_node_id,
                edge.relationship_type,
                edge.observed_at,
                edge.properties,
            ),
            option=orjson.OPT_SORT_KEYS,
        )
    except orjson.JSONEncodeError:
        raise GolDenied("Causal relationship unavailable") from None
    return hashlib.sha256(encoded).digest()


def _discovery_identity(window: ObservationWindow) -> str:
    """Bind the scalar study projection and discovery-only graph inputs.

    Stream each extra feature separately to avoid copying the entire window.
    Positions bind vectors to the ordered observations in the scalar digest.
    """
    digest = hashlib.sha256(source_digest(window).encode("ascii"))
    for position, row in enumerate(window.observations):
        if row.embeddings:
            digest.update(
                orjson.dumps(
                    (position, row.embeddings), option=orjson.OPT_SORT_KEYS
                )
            )
    # AGE may return an arbitrary permutation. Discovery counts occurrences,
    # so retain duplicates while sorting only fixed-width commitments.
    digest.update(b"\x00relationships/v1\x00")
    for occurrence in sorted(map(_relationship_digest, window.relationships)):
        digest.update(occurrence)
    return digest.hexdigest()


def _parse_entity_target(target: str) -> str | None:
    if not target.startswith("entity:"):
        return None
    entity_id = target.split("entity:", 1)[1].strip()
    return entity_id or None


async def _successful_run(
    client: PostgresClient, tenant_id: str, cache_key: str, target: str
) -> GolEffect | None:
    """Return the signed evidence for an exact, currently admitted cache hit."""
    if active_gol_lease() is None:
        raise GolDenied("Causal cache requires an admitted generation")
    async with client.tenant_connection(tenant_id) as conn:
        result = await conn.execute(
            """
            SELECT result_summary
            FROM causal_runs
            WHERE tenant_id = %s AND cache_key = %s AND target = %s
            """,
            (tenant_id, cache_key, target),
        )
        row = await result.fetchone()
    if row is None:
        return None
    (metadata,) = cast(tuple[object], row)
    effect = _read_evidence(metadata, fields=("cache_key", "target", "status"))
    (signed,) = await _admitted_evidence((effect,), tenant_id)
    if signed.get("cache_key") != cache_key or signed.get("target") != target:
        raise GolDenied("Causal cache scope changed")
    return effect if signed.get("status") == "success" else None


def _causal_run_value(summary: Mapping[str, object]) -> dict[str, JsonValue]:
    """Keeps every result column individually governable by GOL."""
    typed = _JSON_OBJECT.validate_python(dict(summary))
    estimates = typed.pop("root_estimates", [])
    if not isinstance(estimates, list) or not all(
        isinstance(row, dict) for row in estimates
    ):
        raise CausalJobError("Causal estimates unavailable")
    for column, attribute in _ESTIMATE_COLUMNS:
        typed[column] = [
            row[attribute] for row in estimates if isinstance(row, dict)
        ]
    for column in (
        "persisted_edges",
        "causal_links",
        "validated_effects",
        "entity_scope_size",
        "event_scope_size",
        "observation_count",
        "relationship_count",
    ):
        if column in typed:
            typed[column] = str(typed[column])
    return typed


class _CacheAlreadyCommitted(Exception):
    """Abort the losing fence before reauthorizing the winning cache entry."""


@dataclass(frozen=True, slots=True)
class _CausalCacheWrite:
    cache_key: str
    target: str
    window_start: datetime
    window_end: datetime
    status: Literal["success", "skipped", "failed"]
    result_summary: Mapping[str, object]

    def effect(self, tenant_id: str) -> GolEffect:
        return make_gol_state_effect(
            operation="write",
            tenant_id=tenant_id,
            destination="causal_state",
            purpose="causal_analysis",
            instance_id=scoped_instance_id("causal-cache:" + self.cache_key),
            proposal={
                **_causal_run_value(self.result_summary),
                "cache_key": self.cache_key,
                "target": self.target,
                "window_start": self.window_start.isoformat(),
                "window_end": self.window_end.isoformat(),
                "status": self.status,
            },
        )

    async def write(
        self,
        connection: AsyncConnection[TupleRow],
        tenant_id: str,
        effect: GolEffect,
        receipt: str | None,
    ) -> bool:
        """Reserve this key for the transaction unless success has committed."""
        if not receipt or effect.proposal is None:
            raise GolDenied("Causal cache receipt unavailable")
        cursor = await connection.execute(
            """
            INSERT INTO causal_runs (
                tenant_id, cache_key, target, window_start, window_end,
                status, result_summary
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
            ON CONFLICT (tenant_id, cache_key) DO UPDATE SET
                created_at = NOW(),
                status = EXCLUDED.status,
                result_summary = EXCLUDED.result_summary,
                window_start = EXCLUDED.window_start,
                window_end = EXCLUDED.window_end,
                target = EXCLUDED.target
            WHERE causal_runs.status <> 'success'
            """,
            (
                tenant_id,
                self.cache_key,
                self.target,
                self.window_start,
                self.window_end,
                self.status,
                orjson.dumps(
                    {
                        "gol_value": effect.proposal,
                        "gol_receipt": receipt,
                        "gol_symbol_key": effect.target,
                        "gol_id": effect.instance_id,
                    }
                ).decode(),
            ),
        )

        return cursor.rowcount == 1


async def _reserve_causal_cache(
    connection: AsyncConnection[TupleRow], tenant_id: str, cache_key: str
) -> None:
    """Serialize writers before obtaining a Gateway permit for this key."""
    await connection.execute(
        """
        SELECT pg_advisory_xact_lock(
            hashtextextended('causal-cache:' || %s || ':' || %s, 0)
        )
        """,
        (tenant_id, cache_key),
    )
    cursor = await connection.execute(
        """
        SELECT EXISTS (
            SELECT 1 FROM causal_runs
            WHERE tenant_id = %s AND cache_key = %s AND status = 'success'
        )
        """,
        (tenant_id, cache_key),
    )
    committed = await cursor.fetchone()
    if committed == (True,):
        raise _CacheAlreadyCommitted()
    if committed != (False,):
        raise CausalJobError("Causal cache ownership unavailable")


@asynccontextmanager
async def _causal_transaction(
    client: PostgresClient,
    tenant_id: str,
    effects: Sequence[GolEffect],
    fence: ExecutionFence | None,
    *,
    cache_key: str | None = None,
) -> AsyncGenerator[tuple[AsyncConnection[TupleRow], tuple[str | None, ...]]]:
    """Keep one exact Gateway permit through commit or rollback.

    A cache writer reserves the key before asking Gateway for a write permit.
    Readers put the transaction entirely inside their already active permit.
    All operations must fit in the initial batch.
    """
    if len(effects) > _MAX_GOL_EFFECTS:
        raise GolDenied("Causal effects exceed the Gateway batch limit")
    deadline = asyncio.get_running_loop().time() + _EFFECT_BUDGET_SECONDS
    db_transaction = client.tenant_connection(
        tenant_id, execution_fence=fence, effect_deadline=deadline
    )
    async with asyncio.timeout_at(deadline), AsyncExitStack() as reservation:
        connection: AsyncConnection[TupleRow] | None = None
        if cache_key is not None:
            connection = await reservation.enter_async_context(db_transaction)
            await _reserve_causal_cache(connection, tenant_id, cache_key)

        # The existing transaction now commits or rolls back before the
        # Gateway effect permit is completed. A denied permit leaves the
        # reservation with the outer stack so the provisional fence rolls back.
        async with (
            protected_gol_effects(effects, tenant_id=tenant_id) as receipts,
            reservation.pop_all() as transaction,
        ):
            if len(receipts) != len(effects) or any(
                effect.operation == "write" and not receipt
                for effect, receipt in zip(effects, receipts, strict=True)
            ):
                raise GolDenied("Causal write receipts unavailable")

            if connection is None:
                connection = await transaction.enter_async_context(
                    db_transaction
                )
            yield connection, receipts


def _read_evidence(
    metadata: object,
    *,
    fields: Sequence[str],
    prefix: str = "gol",
) -> GolEffect:
    """Builds a read request from the signed proposal and its stored scope."""
    if not isinstance(metadata, dict):
        raise GolDenied("Causal evidence unavailable")
    stored = cast(dict[object, object], metadata)
    try:
        value = _JSON_OBJECT.validate_python(
            stored.get(f"{prefix}_value"), strict=True
        )
        effect = GolEffect.model_validate(
            {
                "operation": "read",
                "target": stored.get(f"{prefix}_symbol_key"),
                "destination": "causal_state",
                "purpose": "causal_analysis",
                "instanceId": stored.get(f"{prefix}_id"),
                "receipt": stored.get(f"{prefix}_receipt"),
                "proposal": value,
                "readFields": tuple(
                    field for field in fields if field in value
                ),
            }
        )
    except ValidationError:
        raise GolDenied("Causal evidence unavailable") from None
    if not effect.instance_id or not effect.receipt:
        raise GolDenied("Causal evidence unavailable")
    return effect


async def _admitted_evidence(
    effects: Iterable[GolEffect], tenant_id: str
) -> list[dict[str, JsonValue]]:
    """Keeps every projected value inside the corresponding live permit."""
    batch: list[GolEffect] = []
    values: list[dict[str, JsonValue]] = []
    size = 0
    for effect in effects:
        encoded_size = len(
            orjson.dumps(
                effect.model_dump(mode="json", by_alias=True, exclude_none=True)
            )
        )
        if batch and (len(batch) == 64 or size + encoded_size > 144 * 1024):
            async with protected_gol_effects(batch, tenant_id=tenant_id):
                values.extend(map(_project_evidence, batch))
            batch.clear()
            size = 0
        batch.append(effect)
        size += encoded_size + 1
    if batch:
        async with protected_gol_effects(batch, tenant_id=tenant_id):
            values.extend(map(_project_evidence, batch))
    return values


def _project_evidence(effect: GolEffect) -> dict[str, JsonValue]:
    if effect.proposal is None or effect.read_fields is None:
        raise GolDenied("Causal evidence unavailable")
    return {field: effect.proposal[field] for field in effect.read_fields}


type _StoredStateRow = tuple[datetime, str, object, str, str]
type _StateObservationRow = tuple[datetime, str, Mapping[str, object], str, str]
type _EmbeddingObservationRow = tuple[
    datetime, str, object, str, Mapping[str, object], str
]
type _EventObservationRow = tuple[datetime, str, Mapping[str, object], str]


_STORED_STATE_ROWS = TypeAdapter(list[_StoredStateRow])


def _state_observation(
    row: _StoredStateRow, value: Mapping[str, JsonValue], tenant_id: str
) -> _StateObservationRow:
    """Bind projected evidence to the exact tenant, identity and time of its row."""
    created_at, state_type, _, entity_id, event_id = row
    if tuple(value.get(field) for field in _STATE_SCOPE) != (
        tenant_id,
        entity_id,
        event_id,
        state_type,
    ):
        raise GolDenied("Causal observation scope changed")

    observed_at = value.get("event_time")
    try:
        if (
            not isinstance(observed_at, str)
            or datetime.fromisoformat(observed_at) != created_at
        ):
            raise GolDenied("Causal observation time changed")
    except ValueError:
        raise GolDenied("Causal observation time unavailable") from None

    numeric: dict[str, object] = {}
    if "confidence" in value:
        numeric["confidence"] = value["confidence"]
    names, scalars = value.get("scalar_names"), value.get("scalar_values")
    if names is not None or scalars is not None:
        if (
            not isinstance(names, list)
            or not isinstance(scalars, list)
            or len(names) != len(scalars)
            or not all(
                isinstance(name, str) and name not in numeric for name in names
            )
            or len(set(names)) != len(names)
        ):
            raise GolDenied("Causal scalar observation unavailable")
        numeric["scalar_evidence"] = dict(zip(names, scalars, strict=True))
    return created_at, state_type, numeric, entity_id, event_id


async def _load_state_rows(
    client: PostgresClient,
    *,
    tenant_id: str,
    entity_ids: Sequence[str],
    window_start: datetime,
    window_end: datetime,
    max_rows: int,
) -> tuple[_StateObservationRow, ...]:
    if active_gol_lease() is None:
        raise GolDenied("Causal evidence requires an admitted generation")
    if not entity_ids:
        return ()
    async with client.tenant_connection(tenant_id) as conn:
        result = await conn.execute(
            """
            SELECT event_time, state_type, state_value, entity_id, event_id
            FROM entity_states
            WHERE tenant_id = %s AND event_time >= %s AND event_time <= %s
              AND entity_id = ANY(%s::text[])
            ORDER BY event_time, entity_id, event_id, state_type
            LIMIT %s
            """,
            (
                tenant_id,
                window_start,
                window_end,
                list(entity_ids),
                max_rows + 1,
            ),
        )
        raw_rows = await result.fetchall()
    if len(raw_rows) > max_rows:
        raise GolDenied("Causal evidence exceeds the collection budget")

    try:
        rows = _STORED_STATE_ROWS.validate_python(raw_rows, strict=True)
    except ValidationError:
        raise GolDenied("Causal state rows unavailable") from None
    effects = (
        _read_evidence(
            metadata, fields=_STATE_SCOPE + _STATE_FEATURES, prefix="gol_state"
        )
        for _, _, metadata, _, _ in rows
    )
    values = await _admitted_evidence(effects, tenant_id)
    return tuple(
        _state_observation(row, value, tenant_id)
        for row, value in zip(rows, values, strict=True)
    )


async def _load_embedding_rows(
    client: PostgresClient,
    *,
    tenant_id: str,
    profile: EmbeddingProfile | None,
    entity_ids: Sequence[str],
    window_start: datetime,
    window_end: datetime,
    max_rows: int,
) -> tuple[_EmbeddingObservationRow, ...]:
    if profile is None:
        return ()
    async with protected_gol_state_effect(
        operation="read",
        tenant_id=tenant_id,
        destination="causal_state",
        purpose="causal_analysis",
    ):
        if not entity_ids:
            return ()
        async with client.tenant_connection(tenant_id) as conn:
            result = await conn.execute(
                """
                SELECT created_at, modality, embedding, entity_id, metadata, id
                """
                + INDEXED_OBSERVATIONS
                + """
                  AND created_at >= %s AND created_at <= %s
                  AND entity_id = ANY(%s::text[])
                ORDER BY created_at ASC, id ASC
                LIMIT %s
                """,
                (
                    *indexed_observation_parameters(tenant_id, profile),
                    window_start,
                    window_end,
                    list(entity_ids),
                    max_rows,
                ),
            )
            rows = cast(list[_EmbeddingObservationRow], await result.fetchall())
        return tuple(rows)


async def _load_event_rows(
    client: PostgresClient,
    *,
    tenant_id: str,
    event_ids: Sequence[str],
    window_start: datetime,
    window_end: datetime,
    max_rows: int,
) -> tuple[_EventObservationRow, ...]:
    async with protected_gol_state_effect(
        operation="read",
        tenant_id=tenant_id,
        destination="causal_state",
        purpose="causal_analysis",
    ):
        if not event_ids:
            return ()
        async with client.tenant_connection(tenant_id) as conn:
            result = await conn.execute(
                """
                SELECT event_time, event_type, properties, event_id
                FROM eskg_events
                WHERE event_time >= %s AND event_time <= %s
                  AND event_id = ANY(%s::text[])
                ORDER BY event_time ASC, event_id ASC
                LIMIT %s
                """,
                (window_start, window_end, list(event_ids), max_rows),
            )
            rows = cast(list[_EventObservationRow], await result.fetchall())
        return tuple(rows)


def _coerce_vector(value: object) -> tuple[float, ...]:
    """Normalizes pgvector codecs while rejecting malformed dense evidence."""
    if isinstance(value, str):
        stripped = value.strip().removeprefix("[").removesuffix("]")
        if not stripped:
            return ()
        return tuple(float(part) for part in stripped.split(","))
    if isinstance(value, Iterable) and not isinstance(
        value, (str, bytes, Mapping)
    ):
        parts = cast(
            Iterable[str | bytes | SupportsFloat | SupportsIndex], value
        )
        return tuple(float(part) for part in parts)
    raise ValueError("unsupported embedding representation")


def _numeric_properties(values: Mapping[str, object]) -> dict[str, float]:
    """Selects only finite-compatible scalar evidence for causal discovery."""
    numeric = {
        key: float(value)
        for key, value in values.items()
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    }
    evidence = values.get("scalar_evidence")
    if isinstance(evidence, Mapping):
        scalar_fields = cast(Mapping[object, object], evidence)
        numeric.update(
            {
                key: float(value)
                for key, value in scalar_fields.items()
                if isinstance(key, str)
                and isinstance(value, (int, float))
                and not isinstance(value, bool)
            }
        )
    return numeric


def _relationship_properties(
    values: Mapping[str, object],
) -> dict[str, str | float | int | bool | None]:
    # orjson encodes nonfinite floats as null. Reject before computing an
    # identity so a malformed property cannot replay a valid null value.
    if any(isinstance(v, float) and not isfinite(v) for v in values.values()):
        raise GolDenied("Causal relationship unavailable")
    return {
        key: value
        for key, value in values.items()
        if isinstance(value, _SIMPLE_PROPERTY_TYPES)
    }


def _relationship_timestamp(
    properties: Mapping[str, object],
    window_start: datetime,
    window_end: datetime,
) -> datetime | None:
    """Admit an observation no earlier than every supplied evidence clock.

    An event time and the time it became observable can differ. The current
    observation contract carries one instant. Reject an unknown clock or a
    clock outside the slice instead of fabricating a time at its boundary.
    """
    available: datetime | None = None
    for key in ("timestamp", "observed_at"):
        if key not in properties:
            continue
        value = properties[key]
        try:
            parsed = (
                datetime.fromisoformat(value)
                if isinstance(value, str)
                else value
            )
            if not isinstance(parsed, datetime) or parsed.utcoffset() is None:
                return None
            instant = parsed.astimezone(UTC)
        except (OverflowError, ValueError):
            return None
        if not window_start <= instant <= window_end:
            return None
        available = instant if available is None else max(available, instant)
    return available


def _build_observation_window(
    *,
    window_start: datetime,
    window_end: datetime,
    bucket_seconds: float,
    state_rows: Sequence[_StateObservationRow],
    embedding_rows: Sequence[_EmbeddingObservationRow],
    relationship_rows: Sequence[tuple[str, str, str, Mapping[str, object]]],
    event_rows: Sequence[_EventObservationRow] = (),
    predictions: tuple[Observation, ...] = (),
) -> ObservationWindow:
    """Builds Amarth's native contract from normalized relational and AGE rows."""
    observations: list[Observation] = []
    for observed_at, state_type, state_value, entity_id, event_id in state_rows:
        observations.append(
            Observation(
                observation_id=f"state:{event_id}:{state_type}",
                graph_node_id=entity_id,
                observed_at=observed_at,
                observation_type=state_type,
                scalar_values=_numeric_properties(state_value),
            )
        )
    for (
        observed_at,
        modality,
        vector,
        entity_id,
        metadata,
        row_id,
    ) in embedding_rows:
        state_type_value = metadata.get("state_type")
        observation_type = (
            state_type_value
            if isinstance(state_type_value, str) and state_type_value
            else f"{modality.title()}Embedding"
        )
        observations.append(
            Observation(
                observation_id=f"embedding:{row_id}",
                graph_node_id=entity_id,
                observed_at=observed_at,
                observation_type=observation_type,
                embeddings={f"{modality}_embedding": _coerce_vector(vector)},
            )
        )
    for observed_at, event_type, properties, event_id in event_rows:
        scalar_values = {"presence": 1.0, **_numeric_properties(properties)}
        observations.append(
            Observation(
                observation_id=f"event:{event_id}",
                graph_node_id=event_id,
                observed_at=observed_at,
                observation_type=event_type,
                scalar_values=scalar_values,
            )
        )

    if predictions:
        alias = predictions[0].observation_type
        if any(row.observation_type == alias for row in observations):
            raise GolDenied("Ambiguous observation type")
        observations.extend(predictions)

    relationships = tuple(
        GraphRelationshipObservation(
            source_node_id=source,
            target_node_id=target,
            relationship_type=relationship_type,
            observed_at=available,
            properties=_relationship_properties(properties),
        )
        for source, target, relationship_type, properties in relationship_rows
        if (
            available := _relationship_timestamp(
                properties, window_start, window_end
            )
        )
        is not None
    )
    return ObservationWindow(
        start=window_start,
        end=window_end,
        bucket=timedelta(seconds=bucket_seconds),
        observations=tuple(observations),
        relationships=relationships,
    )


def _root_estimates(
    entity_id: str, links: Sequence[CausalLink]
) -> list[dict[str, JsonValue]]:
    """Project statistics into the closed CausalRun column set.

    For temporal discovery the legacy confidence column repeats descriptive
    stability. CausalRun cannot transport local windows or a score-kind tag.
    No window-level significance is projected for multi-window analyses.
    """
    estimates: list[dict[str, JsonValue]] = [
        {
            "effect_size": link.effect_size,
            "confidence_score": link.confidence_score,
            "time_lag_seconds": link.time_lag_seconds,
            "p_value": link.p_value,
            "q_value": link.q_value,
            "stability": link.stability,
            "supports_counterfactual": False,
        }
        for link in links
        if entity_id in link.target_node_ids
    ]
    return estimates[:256]


async def _drain_owned[T](work: asyncio.Future[T]) -> None:
    """Join work after failure without replacing the caller's primary outcome."""
    while not work.done():
        try:
            await asyncio.wait((work,))
        except asyncio.CancelledError:
            continue
    if not work.cancelled():
        # Consume any secondary failure before relinquishing resource ownership.
        _ = work.exception()


async def _owned_thread[**P, T](
    fn: Callable[P, T], *args: P.args, **kwargs: P.kwargs
) -> T:
    """Do not relinquish private validation work when its host is cancelled."""
    job = asyncio.create_task(asyncio.to_thread(fn, *args, **kwargs))
    try:
        return await asyncio.shield(job)
    except asyncio.CancelledError:
        await _drain_owned(job)
        raise


async def _partition_evidence(
    spec: CausalSliceSpec,
    window_start: datetime,
    window_end: datetime,
    bucket: timedelta,
    cache_payload: dict[str, object],
) -> tuple[Observation, ...]:
    """Authorize and pin the complete projection before querying causal caches."""
    source = spec.partition_input
    predictions: tuple[Observation, ...] = ()
    if source is not None:
        payload = await read_partition_result()
        projection = asyncio.create_task(
            asyncio.to_thread(
                project_result,
                source,
                payload,
                window_start,
                window_end,
                analysis_bucket=bucket,
                require_measurements=spec.investigation is not None,
            )
        )
        try:
            predictions = await asyncio.shield(projection)
        except asyncio.CancelledError:
            await _drain_owned(projection)
            raise
        check_grid(predictions, spec.lookback // bucket + 1)
        if len(predictions) > spec.max_states:
            raise GolDenied("Partition evidence exceeds the observation budget")
        cache_payload["partition_input"] = source.model_dump(mode="json")
        cache_payload["report"] = _make_cache_key(payload)
    return predictions


def _analyze(
    window: ObservationWindow,
    outcome: str,
    duration: str | None,
    study: Investigation | None,
    parent: Predecessor | None,
) -> AnalysisResult | Report:
    """Keep statistical links separate from claims under supplied causal hypotheses."""
    if study is None:
        # Positive-lag feedback is descriptive and skips effect estimation.
        return AmarthRouter(strict_dag=False).analyze_observation_window(
            window, outcome, analysis_window_size=duration
        )
    if parent is None:
        return investigate(study, window, predecessor=None)
    return investigate(
        study,
        window,
        predecessor=parent.guide.predecessor,
        revision_plan=parent.guide,
    )


async def _admit_predecessor(
    client: PostgresClient,
    tenant: str,
    target: str,
    plan: Investigation,
    bucket_seconds: float,
) -> Predecessor | None:
    """Reauthorize the exact predecessor before recording a revision."""
    key = plan.previous_run
    if key is None:
        return None
    async with client.tenant_connection(tenant) as connection:
        cursor = await connection.execute(
            "SELECT result_summary FROM causal_runs WHERE tenant_id=%s AND target=%s AND cache_key=%s AND status='success'",
            (tenant, target, key),
        )
        row = await cursor.fetchone()
    if row is None:
        raise GolDenied("Missing investigation predecessor")
    (metadata,) = cast(tuple[object], row)
    effect = _read_evidence(
        metadata, fields=("cache_key", "status", "target", "investigation")
    )
    (signed,) = await _admitted_evidence((effect,), tenant)
    previous = signed.get("investigation")
    if (
        signed.get("cache_key") != key
        or signed.get("status") != "success"
        or signed.get("target") != target
        or not isinstance(previous, str)
    ):
        raise GolDenied("Invalid investigation predecessor")
    return await _owned_thread(
        Predecessor.bind, effect, previous, plan, bucket_seconds, key
    )


class AmarthCausalRunner:
    """Analyze tenant-scoped evidence and publish one fenced CausalRun."""

    def __init__(
        self,
        pg: PostgresClient,
        graph: GraphStore,
        tenant_id: str,
        spec: CausalSliceSpec | None = None,
        target_outcome: str | None = None,
        window_size: str | None = None,
        *,
        embedding_profile: EmbeddingProfile | None = None,
    ) -> None:
        # Only the trusted caller can provide a live Registry approval.
        # Pipeline parameters never substitute for this contract.
        self._embedding_profile = embedding_profile
        self._pg = pg
        self._graph = graph
        self._tenant_id = normalize_tenant_id(tenant_id)
        self.spec = spec
        self.target_outcome = target_outcome
        self.window_size = window_size

    async def run(
        self,
        *,
        spec: CausalSliceSpec | None = None,
        target_outcome: str | None = None,
        window_size: str | None = None,
        at: datetime | None = None,
        execution_fence: ExecutionFence | None = None,
    ) -> dict[str, JsonValue]:
        """Run tenant-bound causal inference and persist only a completed result.

        Cancellation drains an admitted native analysis before leaving the
        request scope. The native outcome is discarded on that path.

        The Rust worker supplies an immutable occurrence and its private fence.
        Cache updates, graph mutations and the replay outcome commit together.
        A committed success owns its cache key. Reusing its result requires
        a fresh Gateway read permit for the contender's execution fence.
        """
        effective_spec = spec or self.spec
        effective_outcome = target_outcome or self.target_outcome
        effective_window = window_size or self.window_size
        if effective_spec is None or not effective_outcome:
            raise CausalJobError(
                "Incomplete configuration context: specification or target "
                "outcome is missing."
            )

        bucket = _bucket_timedelta(effective_spec.bucket)
        bucket_seconds = bucket.total_seconds()
        window_start, window_end, generation_id = self._admit_occurrence(
            at, execution_fence, bucket, effective_spec.lookback
        )
        cache_payload: dict[str, object] = {
            # Earlier studies did not replay the grid and cohort selection.
            "v": 19 if effective_spec.investigation is None else 21,
            "embedding_space": self._embedding_profile.space_id
            if self._embedding_profile
            else None,
            "gol_generation": generation_id,
            "tenant_id": self._tenant_id,
            "target": effective_spec.target,
            "window_start": window_start.isoformat(),
            "window_end": window_end.isoformat(),
            "bucket_seconds": bucket_seconds,
            "target_outcome": effective_outcome,
            "analysis_window": effective_window,
            "k_min": effective_spec.k_min,
            "k_max": effective_spec.k_max,
            "max_vertices": effective_spec.max_vertices,
            "max_states": effective_spec.max_states,
            "max_events": effective_spec.max_events,
            "include_presence_links": effective_spec.include_presence_links,
        }
        source = effective_spec.partition_input
        study = effective_spec.investigation
        dependencies: tuple[GolEffect, ...] = ()
        parent: Predecessor | None = None
        if study is not None:
            if study.outcome_feature != effective_outcome:
                raise CausalJobError("Mismatched investigation response")
            parent = await _admit_predecessor(
                self._pg,
                self._tenant_id,
                effective_spec.target,
                study,
                bucket_seconds,
            )
            cache_payload.update(
                investigation=study.model_dump(mode="json"),
                methods=[
                    m.model_dump(mode="json") for m in method_identity(study)
                ],
            )
            if parent is not None:
                dependencies = (parent.read,)
                cache_payload.update(
                    predecessor=parent.guide.predecessor,
                    parent_receipt=parent.receipt,
                    revision_plan=parent.guide.model_dump(mode="json"),
                )
        # Freeze the prospective design before either source can expose
        # present outcomes. The parent stays pinned through commit or reuse.
        predictions = await _partition_evidence(
            effective_spec, window_start, window_end, bucket, cache_payload
        )
        entity_id = _parse_entity_target(effective_spec.target)
        standalone = (
            source is not None and effective_spec.target == source.target
        )
        if standalone and predictions:
            entity_id = predictions[0].graph_node_id
        if not entity_id or (source is not None and not predictions):
            return await self._skip(
                effective_spec,
                _make_cache_key(cache_payload),
                window_start,
                window_end,
                "empty_slice"
                if source is not None and not predictions
                else "unsupported_target",
                execution_fence,
                dependencies,
            )

        (
            observation_window,
            entity_count,
            event_count,
        ) = await self._collect_window(
            effective_spec, entity_id, window_start, window_end, predictions
        )
        cache_payload.update(
            _selection_cache_fields(
                effective_spec,
                standalone=standalone,
                entities=entity_count,
                events=event_count,
                relationships=len(observation_window.relationships),
            )
        )
        if study is not None and not observation_window.observations:
            return await self._skip(
                effective_spec,
                _make_cache_key(cache_payload),
                window_start,
                window_end,
                "empty_slice",
                execution_fence,
                dependencies,
            )

        # A late correction can occur under the same GOL generation.
        # Complete authorization and collection before reading a success.
        roster = await _owned_thread(
            _discovery_identity if study is None else source_digest,
            observation_window,
        )
        cache_payload["observations"] = roster
        cache_key = _make_cache_key(cache_payload)
        cached = await _successful_run(
            self._pg, self._tenant_id, cache_key, effective_spec.target
        )
        if cached is not None:
            return await self._report_cache_hit(
                cached, cache_key, execution_fence, dependencies
            )
        if not observation_window.observations:
            return await self._skip(
                effective_spec,
                cache_key,
                window_start,
                window_end,
                "empty_slice",
                execution_fence,
            )

        try:
            result = await _owned_thread(
                _analyze,
                observation_window,
                effective_outcome,
                effective_window,
                study,
                parent,
            )
        except (ValueError, TypeError, RuntimeError):
            outcome = await self._write_run(
                _CausalCacheWrite(
                    cache_key,
                    effective_spec.target,
                    window_start,
                    window_end,
                    "failed",
                    {"error": "causal_analysis_failed"},
                ),
                {"status": "failed", "cache_key": cache_key},
                execution_fence,
                dependencies,
            )
            if outcome["status"] == "skipped":
                return outcome
            raise CausalJobError("Causal analysis unavailable") from None

        if study is not None:
            if not isinstance(result, Report):
                raise GolDenied("Missing investigation result")
            summary = await _owned_thread(
                study_summary,
                result,
                study,
                observation_window,
                roster,
                parent,
            )
        elif isinstance(result, Report):
            raise GolDenied("Unexpected investigation result")
        elif result["metadata"].get("windows_analyzed") == 0:
            return await self._skip(
                effective_spec,
                cache_key,
                window_start,
                window_end,
                "insufficient_temporal_support",
                execution_fence,
            )
        else:
            summary = self._link_summary(result, entity_id, execution_fence)
        summary.update(
            entity_scope_size=entity_count,
            event_scope_size=event_count,
            observation_count=len(observation_window.observations),
            relationship_count=len(observation_window.relationships),
        )
        output: dict[str, JsonValue] = {
            "status": "success",
            "cache_key": cache_key,
        }
        return await self._write_run(
            _CausalCacheWrite(
                cache_key,
                effective_spec.target,
                window_start,
                window_end,
                "success",
                summary,
            ),
            output,
            execution_fence,
            dependencies,
        )

    def _admit_occurrence(
        self,
        at: datetime | None,
        execution_fence: ExecutionFence | None,
        bucket: timedelta,
        lookback: timedelta,
    ) -> tuple[datetime, datetime, str]:
        """Resolve exact UTC bounds and admitted generation before any cache access."""
        if execution_fence is not None and (
            execution_fence.tenant_id != self._tenant_id or at is None
        ):
            raise ExecutionFenceLost()
        now = at if at is not None else datetime.now(UTC)
        if now.utcoffset() is None:
            raise CausalJobError("Causal occurrence must include a UTC offset")
        epoch = datetime(1970, 1, 1, tzinfo=UTC)
        try:
            elapsed = now.astimezone(UTC) - epoch
            window_end = epoch + (elapsed // bucket) * bucket
            window_start = window_end - lookback
        except OverflowError as exc:
            raise CausalJobError("Causal window exceeds the UTC range") from exc
        lease = active_gol_lease()
        if lease is None:
            raise GolDenied("Causal analysis requires an admitted generation")
        if lease.tenant_id != self._tenant_id:
            raise GolDenied("Causal admission tenant does not match the runner")
        return window_start, window_end, lease.generation_id

    @staticmethod
    def _link_summary(
        result: AnalysisResult,
        entity_id: str,
        fence: ExecutionFence | None,
    ) -> dict[str, object]:
        """Retain authorized statistics without asserting graph causation.

        The observational path has no identification or intervention
        certificate. Neither a legacy flag nor a reported estimate can
        authorize a CAUSES write. Preserve the existing fenced report bound
        even though only the run itself now requires a write receipt.
        """
        links = result["causal_links"]
        if fence is not None and len(links) + 1 > _MAX_GOL_EFFECTS:
            raise GolDenied("Causal report exceeds the Gateway batch limit")
        return {
            "root_estimates": _root_estimates(entity_id, links),
            "persisted_edges": 0,
            "causal_links": len(links),
            "validated_effects": 0,
            "counterfactual_ready": False,
        }

    async def _collect_window(
        self,
        spec: CausalSliceSpec,
        entity_id: str,
        window_start: datetime,
        window_end: datetime,
        predictions: tuple[Observation, ...],
    ) -> tuple[ObservationWindow, int, int]:
        """Apply shared observation and event budgets to either evidence source."""
        source = spec.partition_input
        standalone = source is not None and spec.target == source.target
        if standalone:
            entity_scope = ()
            event_ids = (entity_id,)
            state_rows = ()
            embedding_rows = ()
            event_rows = ()
            relationship_rows = ()
        elif spec.k_max == 0:
            entity_scope = (entity_id,)
            state_rows = await _load_state_rows(
                self._pg,
                tenant_id=self._tenant_id,
                entity_ids=entity_scope,
                window_start=window_start,
                window_end=window_end,
                max_rows=spec.max_states,
            )
            event_ids = tuple(dict.fromkeys(row[4] for row in state_rows))
            if len(event_ids) > spec.max_events:
                raise GolDenied(
                    "Causal event scope exceeds the collection budget"
                )
            embedding_rows = ()
            event_rows = ()
            relationship_rows = ()
        else:
            (
                entity_scope,
                event_ids,
                state_rows,
                embedding_rows,
                event_rows,
                relationship_rows,
            ) = await self._graph_window(
                spec, entity_id, window_start, window_end
            )
        if predictions:
            event_ids = tuple(
                dict.fromkeys(
                    (*event_ids, *(row.graph_node_id for row in predictions))
                )
            )
            if (
                len(event_ids) > spec.max_events
                or len(predictions) + len(state_rows) > spec.max_states
            ):
                raise GolDenied(
                    "Partition evidence exceeds the observation budget"
                )
        observation_window = _build_observation_window(
            predictions=predictions,
            window_start=window_start,
            window_end=window_end,
            bucket_seconds=_bucket_timedelta(spec.bucket).total_seconds(),
            state_rows=state_rows,
            embedding_rows=embedding_rows,
            relationship_rows=relationship_rows,
            event_rows=event_rows,
        )

        return observation_window, len(entity_scope), len(event_ids)

    async def _write_run(
        self,
        cache: _CausalCacheWrite,
        result: dict[str, JsonValue],
        fence: ExecutionFence | None,
        dependencies: tuple[GolEffect, ...] = (),
    ) -> dict[str, JsonValue]:
        effect = cache.effect(self._tenant_id)
        try:
            async with _causal_transaction(
                self._pg,
                self._tenant_id,
                (*dependencies, effect),
                fence,
                cache_key=cache.cache_key,
            ) as (connection, receipts):
                *_, cache_receipt = receipts
                if not await cache.write(
                    connection, self._tenant_id, effect, cache_receipt
                ):
                    raise GolDenied("Causal cache changed during publication")

                if fence is not None:
                    await fence.record_result(connection, result)
        except _CacheAlreadyCommitted:
            cached = await _successful_run(
                self._pg, self._tenant_id, cache.cache_key, cache.target
            )
            if cached is None:
                raise GolDenied(
                    "Committed causal evidence unavailable"
                ) from None
            return await self._report_cache_hit(
                cached, cache.cache_key, fence, dependencies
            )
        return result

    async def _report_cache_hit(
        self,
        cached: GolEffect,
        cache_key: str,
        fence: ExecutionFence | None,
        dependencies: tuple[GolEffect, ...],
    ) -> dict[str, JsonValue]:
        result: dict[str, JsonValue] = {
            "status": "skipped",
            "reason": "cache_hit",
            "cache_key": cache_key,
        }
        if fence is not None:
            async with _causal_transaction(
                self._pg, self._tenant_id, (*dependencies, cached), fence
            ) as (connection, _):
                await fence.record_result(connection, result)
        elif dependencies:
            async with protected_gol_effects(
                (*dependencies, cached), tenant_id=self._tenant_id
            ):
                return result
        return result

    async def _graph_window(
        self,
        spec: CausalSliceSpec,
        entity_id: str,
        window_start: datetime,
        window_end: datetime,
    ) -> tuple[
        tuple[str, ...],
        tuple[str, ...],
        tuple[_StateObservationRow, ...],
        tuple[_EmbeddingObservationRow, ...],
        tuple[_EventObservationRow, ...],
        tuple[tuple[str, str, str, dict[str, JsonValue]], ...],
    ]:
        relationship_types = list(_ALLOWED_ESKG_RELATIONSHIPS)
        if spec.include_presence_links:
            relationship_types.extend(_PRESENCE_PIVOT_RELATIONSHIPS)
        neighborhood = await self._graph.get_entity_k_hop_neighbors(
            entity_id=entity_id,
            k_min=spec.k_min,
            k_max=spec.k_max,
            max_vertices=spec.max_vertices,
            relationship_types=relationship_types,
            tenant_id=self._tenant_id,
            as_of=window_end,
        )
        entity_scope = tuple(dict.fromkeys((entity_id, *neighborhood)))
        event_ids = tuple(
            await self._graph.get_event_ids_for_entities(
                entity_ids=list(entity_scope),
                window_start=window_start,
                window_end=window_end,
                max_events=spec.max_events,
                relationship_types=_PRESENCE_PIVOT_RELATIONSHIPS,
                tenant_id=self._tenant_id,
            )
        )
        vertex_scope = tuple(dict.fromkeys((*entity_scope, *event_ids)))
        readers = (
            asyncio.create_task(
                _load_state_rows(
                    self._pg,
                    tenant_id=self._tenant_id,
                    entity_ids=entity_scope,
                    window_start=window_start,
                    window_end=window_end,
                    max_rows=spec.max_states,
                ),
            ),
            asyncio.create_task(
                _load_embedding_rows(
                    self._pg,
                    profile=self._embedding_profile,
                    tenant_id=self._tenant_id,
                    entity_ids=entity_scope,
                    window_start=window_start,
                    window_end=window_end,
                    max_rows=spec.max_states,
                ),
            ),
            asyncio.create_task(
                _load_event_rows(
                    self._pg,
                    tenant_id=self._tenant_id,
                    event_ids=event_ids,
                    window_start=window_start,
                    window_end=window_end,
                    max_rows=spec.max_events,
                ),
            ),
            asyncio.create_task(
                self._graph.get_relationship_observations(
                    vertex_ids=list(vertex_scope),
                    relationship_types=tuple(relationship_types),
                    tenant_id=self._tenant_id,
                ),
            ),
        )
        joined = asyncio.gather(*readers)
        try:
            (
                state_rows,
                embedding_rows,
                event_rows,
                relationship_rows,
            ) = await asyncio.shield(joined)
        except BaseException:
            for reader in readers:
                if not reader.cancelling():
                    reader.cancel()
            await _drain_owned(
                asyncio.gather(joined, *readers, return_exceptions=True)
            )
            raise

        return (
            entity_scope,
            event_ids,
            state_rows,
            embedding_rows,
            event_rows,
            relationship_rows,
        )

    async def _skip(
        self,
        spec: CausalSliceSpec,
        cache_key: str,
        window_start: datetime,
        window_end: datetime,
        reason: str,
        fence: ExecutionFence | None,
        dependencies: tuple[GolEffect, ...] = (),
    ) -> dict[str, JsonValue]:
        result: dict[str, JsonValue] = {
            "status": "skipped",
            "reason": reason,
            "cache_key": cache_key,
        }
        return await self._write_run(
            _CausalCacheWrite(
                cache_key,
                spec.target,
                window_start,
                window_end,
                "skipped",
                {"reason": reason},
            ),
            result,
            fence,
            dependencies,
        )


def _slice_limit(value: object, *, default: int, minimum: int) -> int:
    if value is None:
        return default
    if not isinstance(value, (str, int, float)):
        raise ValueError("Causal slice limits must be numeric")
    return max(minimum, int(value))


def build_slice_spec_from_step_params(
    params: Mapping[str, object],
) -> CausalSliceSpec:
    """Parse runtime settings for one tenant-scoped observation window."""
    lookback = params.get("lookback")
    if lookback is not None and not isinstance(lookback, str):
        raise ValueError("Causal lookback must be a duration string")

    k_min = _slice_limit(params.get("k_min"), default=1, minimum=0)
    source = (
        PartitionInput.model_validate(params["partition_input"])
        if "partition_input" in params
        else None
    )
    target = str(
        params.get("target") or (source.target if source else "entity:")
    )
    if source and target != source.target and not _parse_entity_target(target):
        raise ValueError("Invalid partition target")
    study = (
        Investigation.model_validate(params["investigation"])
        if "investigation" in params
        else None
    )
    if study is not None and study.outcome_feature != params.get(
        "amarth_target_outcome"
    ):
        raise ValueError("Unbound investigation response")
    if (
        study is not None
        and source is not None
        and not _parse_entity_target(target)
    ):
        raise ValueError(
            "Study requires an entity target for authorized replay"
        )
    return CausalSliceSpec(
        target=target,
        investigation=study,
        partition_input=source,
        lookback=_parse_lookback(lookback),
        bucket=str(params.get("bucket") or "1h"),
        max_events=_slice_limit(
            params.get("max_events") or None, default=20_000, minimum=1
        ),
        max_states=_slice_limit(
            params.get("max_states") or None, default=20_000, minimum=1
        ),
        k_min=k_min,
        k_max=_slice_limit(
            params.get("k_max"), default=max(k_min, 2), minimum=k_min
        ),
        max_vertices=_slice_limit(
            params.get("max_vertices") or None, default=500, minimum=1
        ),
        include_presence_links=bool(params.get("include_presence_links", True)),
    )
