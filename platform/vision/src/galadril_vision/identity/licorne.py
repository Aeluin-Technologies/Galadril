"""Actor-local LI-ESKG adapter."""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import math
import sys
from collections.abc import Awaitable, Sequence
from typing import Protocol, cast, runtime_checkable

import orjson
from galadril_ontology import (
    make_gol_state_effect,
    protected_gol_effects,
    scoped_instance_id,
)
from structlog.stdlib import get_logger

from galadril_vision.common.config import IdentityResolutionConfig
from galadril_vision.identity.contracts import (
    IdentityResolutionError,
    ResolutionDecision,
    ResolutionRequest,
    SpatialEvidence,
)

logger = get_logger(__name__)


class _Candidate(Protocol):
    identity_id: int | None
    backend: int
    key: str


class _CandidateFactory(Protocol):
    def latent(self, identity_id: int) -> _Candidate: ...

    def known(self, backend: int, key: str, snapshot: int) -> _Candidate: ...


class _Observation(Protocol):
    @property
    def payload(self) -> bytes | None: ...


class _ObservationFactory(Protocol):
    def __call__(
        self,
        observation_id: int,
        source_id: int,
        modality_id: int,
        event_time_micros: int,
        payload: bytes,
    ) -> _Observation: ...


class _GeoPoint(Protocol):
    """Opaque native point accepted by the H3 index."""


class _GeoPointFactory(Protocol):
    def __call__(self, latitude: float, longitude: float) -> _GeoPoint: ...


class _H3CandidateIndex(Protocol):
    def cell(self, point: _GeoPoint) -> int: ...

    def register(
        self, key: int, point: _GeoPoint, accuracy_meters: float
    ) -> None: ...

    def query(
        self, point: _GeoPoint, accuracy_meters: float
    ) -> Sequence[int]: ...

    def remove(self, key: int) -> None: ...


class _H3CandidateIndexFactory(Protocol):
    def __call__(
        self, resolution: int, ring_size: int
    ) -> _H3CandidateIndex: ...


class _NativeResolution(Protocol):
    probabilities: Sequence[tuple[str, float]]
    identity_id: int | None
    host_reference: tuple[int, str, int] | None
    action: str
    decision_id: int
    inference_id: int
    created_identity: bool
    iterations: int
    residual: float
    exact: bool


class _ResolutionBatch(Protocol):
    error: object | None
    tickets: Sequence[int]
    resolutions: Sequence[_NativeResolution]
    final_version: int | None


class _AsyncResolver(Protocol):
    def submit(self, observation: _Observation, *, tenant_id: str) -> int: ...

    def flush(self, *, tenant_id: str) -> None: ...

    def next_result(self) -> Awaitable[_ResolutionBatch]: ...

    def close(self) -> None: ...

    def wait_closed(self) -> Awaitable[None]: ...


class _AsyncResolverFactory(Protocol):
    def __call__(self, **kwargs: object) -> _AsyncResolver: ...


class _ScoreContributionFactory(Protocol):
    def __call__(self, *args: object, **kwargs: object) -> object: ...


class _FactorTableFactory(Protocol):
    def __call__(self, *args: object, **kwargs: object) -> _FactorTable: ...


class _FactorTable(Protocol):
    cardinalities: Sequence[int]
    contributions: Sequence[object]
    log_potentials: Sequence[float]


@runtime_checkable
class _LicorneModule(Protocol):
    Candidate: _CandidateFactory
    Observation: _ObservationFactory
    GeoPoint: _GeoPointFactory
    H3CandidateIndex: _H3CandidateIndexFactory
    AsyncResolver: _AsyncResolverFactory
    ScoreContribution: _ScoreContributionFactory
    FactorTable: _FactorTableFactory


class _CalibratedPostgresProvider:
    """LI-ESKG provider over pre-fetched PostgreSQL candidate evidence."""

    __slots__ = ("_config", "_h3", "_licorne")

    def __init__(
        self, licorne: _LicorneModule, config: IdentityResolutionConfig
    ) -> None:
        self._licorne = licorne
        self._config = config
        self._h3 = licorne.H3CandidateIndex(
            config.h3_resolution, config.h3_ring_size
        )

    @property
    def provider_id(self) -> int:
        return self._config.provider_id

    @property
    def schema_id(self) -> int:
        return self._config.schema_id

    @property
    def model_version(self) -> int:
        return self._config.model_version

    @property
    def calibration_id(self) -> int:
        return self._config.calibration_id

    def generate_candidates(
        self, observations: list[_Observation], context: object
    ) -> list[list[_Candidate]]:
        """Uses authorized PostgreSQL identities across isolated native ledgers."""
        del context
        groups: list[list[_Candidate]] = []
        for observation in observations:
            payload = self._payload(observation)
            group: list[_Candidate] = []
            for candidate in self._spatially_gated(payload):
                entity_id = candidate.get("entity_id")
                if not isinstance(entity_id, str) or not entity_id:
                    continue
                group.append(
                    self._licorne.Candidate.known(
                        self._config.postgres_backend_id,
                        entity_id,
                        self._config.host_snapshot,
                    )
                )
            groups.append(group)
        return groups

    def emit_factors(
        self,
        observations: list[_Observation],
        candidates: list[list[_Candidate]],
        context: object,
    ) -> list[_FactorTable]:
        """Emits finite log-domain evidence without treating H3 as a model."""
        del context
        factors: list[_FactorTable] = []
        for variable, (observation, domain) in enumerate(
            zip(observations, candidates, strict=True)
        ):
            if not domain:
                continue
            payload = self._payload(observation)
            evidence = {
                self._candidate_key(item): item
                for item in self._spatially_gated(payload)
            }
            pipeline_probability = _bounded_probability(
                payload.get("pipeline_probability"),
                self._config.probability_epsilon,
            )
            midpoint = _finite_float(
                payload.get("vector_similarity_midpoint"),
                self._config.vector_similarity_midpoint,
            )
            pipeline_llr = _log_odds(
                pipeline_probability, self._config.probability_epsilon
            )
            potentials: list[float] = []
            similarity_llrs: list[float] = []
            for candidate in domain:
                item = evidence.get(self._domain_key(candidate))
                similarity = _finite_float(
                    None if item is None else item.get("similarity"), -1.0
                )
                similarity_probability = _sigmoid(
                    self._config.vector_similarity_scale
                    * (similarity - midpoint)
                )
                similarity_llr = _log_odds(
                    similarity_probability, self._config.probability_epsilon
                )
                combined = (
                    self._config.vector_weight * similarity_llr
                    + self._config.pipeline_probability_weight * pipeline_llr
                )
                bounded = max(
                    -self._config.max_abs_log_likelihood_ratio,
                    min(self._config.max_abs_log_likelihood_ratio, combined),
                )
                potentials.append(bounded)
                similarity_llrs.append(similarity_llr)
            potentials.extend(
                (
                    self._config.new_evidence_log_potential,
                    self._config.noise_evidence_log_potential,
                )
            )
            contributions = [
                self._licorne.ScoreContribution(
                    pipeline_llr,
                    "log_likelihood_ratio",
                    self.provider_id,
                    self.model_version,
                    self.calibration_id,
                    "galadril/pipeline-probability",
                ),
                self._licorne.ScoreContribution(
                    max(similarity_llrs),
                    "log_likelihood_ratio",
                    self.provider_id,
                    self.model_version,
                    self.calibration_id,
                    "galadril/pgvector-cosine-calibration",
                ),
            ]
            factors.append(
                self._licorne.FactorTable(
                    [variable],
                    [len(potentials)],
                    potentials,
                    contributions=contributions,
                )
            )
        return factors

    def h3_cell(self, spatial: SpatialEvidence | None) -> int | None:
        """Returns the native H3 cell for an observation point when present."""
        if spatial is None:
            return None
        point = self._licorne.GeoPoint(spatial.latitude, spatial.longitude)
        return int(self._h3.cell(point))

    def _spatially_gated(
        self, payload: dict[str, object]
    ) -> list[dict[str, object]]:
        """Uses H3 as a conservative gate only where both points are known."""
        raw_candidates = payload.get("candidates")
        if not isinstance(raw_candidates, list):
            return []
        candidates = [
            cast(dict[str, object], item)
            for item in raw_candidates
            if isinstance(item, dict)
        ]
        raw_spatial = payload.get("spatial")
        if not isinstance(raw_spatial, dict):
            return candidates
        point = self._point(raw_spatial)
        if point is None:
            return candidates

        keyed: dict[int, dict[str, object]] = {}
        registered_keys: list[int] = []
        candidates_without_location: list[dict[str, object]] = []
        for candidate in candidates:
            candidate_spatial = candidate.get("spatial")
            if not isinstance(candidate_spatial, dict):
                candidates_without_location.append(candidate)
                continue
            candidate_point = self._point(candidate_spatial)
            if candidate_point is None:
                candidates_without_location.append(candidate)
                continue
            entity_id = candidate.get("entity_id")
            if not isinstance(entity_id, str) or not entity_id:
                continue
            spatial_key = _stable_u64("h3", entity_id)
            accuracy = max(
                0.0,
                _finite_float(candidate_spatial.get("accuracy_meters"), 0.0),
            )
            self._h3.register(spatial_key, candidate_point, accuracy)
            keyed[spatial_key] = candidate
            registered_keys.append(spatial_key)

        observation_accuracy = max(
            0.0, _finite_float(raw_spatial.get("accuracy_meters"), 0.0)
        )
        try:
            allowed = set(self._h3.query(point, observation_accuracy))
        finally:
            for spatial_key in registered_keys:
                self._h3.remove(spatial_key)
        return candidates_without_location + [
            candidate for key, candidate in keyed.items() if key in allowed
        ]

    def _point(self, value: dict[str, object]) -> _GeoPoint | None:
        latitude = _finite_float(value.get("latitude"), math.nan)
        longitude = _finite_float(value.get("longitude"), math.nan)
        if not math.isfinite(latitude) or not math.isfinite(longitude):
            return None
        try:
            return self._licorne.GeoPoint(latitude, longitude)
        except ValueError:
            return None

    def _candidate_key(self, candidate: dict[str, object]) -> str:
        entity_id = candidate.get("entity_id")
        return f"known:{self._config.postgres_backend_id}:{entity_id}"

    @staticmethod
    def _domain_key(candidate: _Candidate) -> str:
        identity_id = candidate.identity_id
        if identity_id is not None:
            return f"identity:{identity_id}"
        return f"known:{candidate.backend}:{candidate.key}"

    @staticmethod
    def _payload(observation: _Observation) -> dict[str, object]:
        payload = observation.payload
        if payload is None:
            raise ValueError("LI-ESKG observations require inline evidence")
        decoded = orjson.loads(payload)
        if not isinstance(decoded, dict):
            raise ValueError("LI-ESKG observation evidence must be an object")
        return cast(dict[str, object], decoded)


class LicorneActorRuntime:
    """Serialize native calculations without retaining cross-request evidence."""

    __slots__ = ("_closed", "_config", "_licorne", "_lock")

    def __init__(
        self,
        config: IdentityResolutionConfig,
        *,
        licorne_module: object | None = None,
    ) -> None:
        self._config = config
        module = _load_licorne() if licorne_module is None else licorne_module
        if not isinstance(module, _LicorneModule):
            raise IdentityResolutionError("LI-ESKG native bindings unavailable")

        self._licorne = module
        self._lock = asyncio.Lock()
        self._closed = False

    async def resolve(self, request: ResolutionRequest) -> ResolutionDecision:
        """Own one native generation for the life of the GOL permit.

        A request always waits for native cleanup before it leaves its permit,
        even when its result was rejected or the caller cancelled the request.
        """
        if self._config.ledger_root is not None:
            raise IdentityResolutionError(
                "Shared native ledgers require provenance"
            )

        effects = (
            make_gol_state_effect(
                operation="transfer",
                tenant_id=request.tenant_id,
                destination="identity_compute",
                purpose="identity_resolution",
            ),
        )
        async with (
            protected_gol_effects(effects, tenant_id=request.tenant_id),
            self._lock,
        ):
            if self._closed:
                raise IdentityResolutionError("LI-ESKG runtime closed")

            provider = _CalibratedPostgresProvider(self._licorne, self._config)
            resolver = self._open_resolver(request.tenant_id, provider)
            try:
                observation_id = _stable_u64(
                    request.tenant_id, request.observation_key
                )
                observation = self._licorne.Observation(
                    observation_id,
                    _stable_u64("source", request.source),
                    _stable_u32("modality", request.modality),
                    request.event_time_micros,
                    self._payload(request),
                )

                ticket = resolver.submit(
                    observation, tenant_id=request.tenant_id
                )
                resolver.flush(tenant_id=request.tenant_id)
                async with asyncio.timeout(self._config.result_timeout_seconds):
                    resolution, version = await self._receive_resolution(
                        resolver, ticket
                    )

                return self._decision(
                    request, provider, resolution, version, observation_id
                )
            finally:
                failure = sys.exception()
                try:
                    await self._release_resolver(resolver)
                except IdentityResolutionError:
                    # The release path logs the secondary failure and closes admission.
                    if failure is None:
                        raise

    async def close(self) -> None:
        """Drain the current request before preventing new native calculations."""
        async with self._lock:
            self._closed = True

    def _open_resolver(
        self, tenant: str, provider: _CalibratedPostgresProvider
    ) -> _AsyncResolver:
        return self._licorne.AsyncResolver(
            providers=[provider],
            tenant_id=tenant,
            queue_capacity=self._config.queue_capacity,
            result_capacity=self._config.result_capacity,
            max_batch_size=self._config.max_batch_size,
            max_batch_latency_ms=self._config.max_batch_latency_ms,
            worker_threads=self._config.worker_threads,
            pool_max_idle=self._config.pool_max_idle,
            host_snapshot=self._config.host_snapshot,
            candidate_snapshot=self._config.candidate_snapshot,
            candidate_log_prior=self._config.candidate_log_prior,
            new_log_prior=self._config.new_log_prior,
            noise_log_prior=self._config.noise_log_prior,
        )

    @staticmethod
    async def _receive_resolution(
        resolver: _AsyncResolver, ticket: int
    ) -> tuple[_NativeResolution, int | None]:
        """Require the single result admitted to this resolver generation."""
        try:
            batch = await resolver.next_result()
        except Exception as error:
            logger.warning(
                "licorne.result.receive_failed", error_type=type(error).__name__
            )
            raise IdentityResolutionError(
                "LI-ESKG result unavailable"
            ) from None

        if batch.error is not None:
            raise IdentityResolutionError("LI-ESKG result unavailable")
        if len(batch.tickets) != 1 or batch.tickets[0] != ticket:
            raise IdentityResolutionError("LI-ESKG result ticket mismatch")
        if len(batch.resolutions) != 1:
            raise IdentityResolutionError("LI-ESKG result cardinality mismatch")

        return batch.resolutions[0], batch.final_version

    async def _release_resolver(self, resolver: _AsyncResolver) -> None:
        """Hold the effect boundary until the native scheduler stops."""
        interrupted = False
        try:
            resolver.close()
            shutdown = asyncio.ensure_future(resolver.wait_closed())
            while not shutdown.done():
                try:
                    await asyncio.shield(shutdown)
                except asyncio.CancelledError:
                    interrupted = True
            if shutdown.cancelled():
                raise IdentityResolutionError(
                    "LI-ESKG native shutdown cancelled"
                )
            shutdown.result()
        except Exception as error:
            self._closed = True
            logger.error(
                "licorne.shutdown.failed", error_type=type(error).__name__
            )
            raise IdentityResolutionError("LI-ESKG shutdown failed") from None

        if interrupted:
            raise asyncio.CancelledError

    def _payload(self, request: ResolutionRequest) -> bytes:
        candidates = []
        for candidate in request.candidates:
            encoded: dict[str, object] = {
                "entity_id": candidate.entity_id,
                "similarity": candidate.similarity,
                "licorne_identity_id": candidate.licorne_identity_id,
            }
            if candidate.spatial is not None:
                encoded["spatial"] = _spatial_dict(candidate.spatial)
            candidates.append(encoded)
        return orjson.dumps(
            {
                "pipeline_probability": request.pipeline_probability,
                "vector_similarity_midpoint": (
                    request.vector_similarity_midpoint
                    if request.vector_similarity_midpoint is not None
                    else self._config.vector_similarity_midpoint
                ),
                "candidates": candidates,
                "spatial": (
                    _spatial_dict(request.spatial)
                    if request.spatial is not None
                    else None
                ),
            }
        )

    def _decision(
        self,
        request: ResolutionRequest,
        provider: _CalibratedPostgresProvider,
        resolution: _NativeResolution,
        final_version: int | None,
        observation_id: int,
    ) -> ResolutionDecision:
        probabilities = tuple(
            (str(label), float(probability))
            for label, probability in resolution.probabilities
        )
        entity_by_licorne = {
            item.licorne_identity_id: item.entity_id
            for item in request.candidates
            if item.licorne_identity_id is not None
        }
        licorne_identity_id = (
            int(resolution.identity_id)
            if resolution.identity_id is not None
            else None
        )
        entity_id: str | None = None
        selected_label: str | None = None
        if resolution.host_reference is not None:
            _, entity_id, _ = resolution.host_reference
            selected = next(
                (
                    candidate
                    for candidate in request.candidates
                    if candidate.entity_id == entity_id
                ),
                None,
            )
            if selected is None:
                raise IdentityResolutionError(
                    "Native identity lacks authorized evidence"
                )
            licorne_identity_id = selected.licorne_identity_id
            selected_label = (
                f"known:{self._config.postgres_backend_id}:{entity_id}"
            )
        elif licorne_identity_id is not None:
            if resolution.created_identity:
                licorne_identity_id = (
                    _stable_u64(request.tenant_id, request.observation_key)
                    & ((1 << 63) - 1)
                    or 1
                )
                entity_id = scoped_instance_id(
                    f"licorne_{licorne_identity_id:016x}"
                )
            else:
                entity_id = entity_by_licorne.get(licorne_identity_id)
                if entity_id is None:
                    raise IdentityResolutionError(
                        "Native identity lacks authorized evidence"
                    )
            selected_label = (
                "new"
                if bool(resolution.created_identity)
                else f"identity:{licorne_identity_id}"
            )
        elif str(resolution.action) == "reject_noise":
            selected_label = "noise"
        selected_probability = next(
            (
                probability
                for label, probability in probabilities
                if label == selected_label
            ),
            None,
        )
        return ResolutionDecision(
            entity_id=entity_id,
            action=str(resolution.action),
            licorne_identity_id=licorne_identity_id,
            observation_id=observation_id,
            decision_id=int(resolution.decision_id),
            inference_id=int(resolution.inference_id),
            probabilities=probabilities,
            selected_probability=selected_probability,
            created_identity=bool(resolution.created_identity),
            final_version=(
                int(final_version) if final_version is not None else None
            ),
            h3_cell=provider.h3_cell(request.spatial),
            iterations=int(resolution.iterations),
            residual=float(resolution.residual),
            exact=bool(resolution.exact),
        )


def _load_licorne() -> object:
    """Loads the optional native dependency only inside a resolving actor."""
    try:
        return importlib.import_module("licorne")
    except ImportError as error:
        raise IdentityResolutionError(
            "LI-ESKG Python binding 'licorne' is required for resolve steps"
        ) from error


def _stable_u64(*parts: str) -> int:
    """Builds a deterministic non-zero unsigned identifier from canonical text."""
    digest = hashlib.blake2b(digest_size=8, person=b"galadril-li")
    for part in parts:
        encoded = part.encode("utf-8")
        digest.update(len(encoded).to_bytes(4, "big"))
        digest.update(encoded)
    return int.from_bytes(digest.digest(), "big") or 1


def _stable_u32(*parts: str) -> int:
    """Builds a deterministic non-zero modality identifier within Rust u32."""
    digest = hashlib.blake2s(digest_size=4, person=b"gala-li")
    for part in parts:
        encoded = part.encode("utf-8")
        digest.update(len(encoded).to_bytes(4, "big"))
        digest.update(encoded)
    return int.from_bytes(digest.digest(), "big") or 1


def _finite_float(value: object, default: float) -> float:
    """Returns a finite scalar or a caller-provided neutral fallback."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    converted = float(value)
    return converted if math.isfinite(converted) else default


def _bounded_probability(value: object, epsilon: float) -> float:
    """Validates probability semantics and bounds log-odds singularities."""
    probability = _finite_float(value, 0.5)
    if not 0.0 <= probability <= 1.0:
        raise ValueError("pipeline probability must be within [0.0, 1.0]")
    return max(epsilon, min(1.0 - epsilon, probability))


def _log_odds(probability: float, epsilon: float) -> float:
    """Converts a calibrated probability to finite log likelihood odds."""
    bounded = max(epsilon, min(1.0 - epsilon, probability))
    return math.log(bounded / (1.0 - bounded))


def _sigmoid(value: float) -> float:
    """Evaluates a numerically stable logistic calibration function."""
    if value >= 0.0:
        exponential = math.exp(-value)
        return 1.0 / (1.0 + exponential)
    exponential = math.exp(value)
    return exponential / (1.0 + exponential)


def _spatial_dict(spatial: SpatialEvidence) -> dict[str, float]:
    """Serializes fixed-size spatial evidence for the native provider boundary."""
    return {
        "latitude": spatial.latitude,
        "longitude": spatial.longitude,
        "accuracy_meters": spatial.accuracy_meters,
    }
