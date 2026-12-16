"""Actor-local LI-ESKG adapter."""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import math
import sys
from collections.abc import Awaitable, Sequence
from dataclasses import dataclass
from threading import Lock
from typing import Protocol, runtime_checkable

import orjson
from galadril_ontology import (
    make_gol_state_effect,
    protected_gol_effects,
    scoped_instance_id,
)
from pydantic import TypeAdapter, ValidationError
from structlog.stdlib import get_logger

from galadril_vision.common.config import IdentityResolutionConfig
from galadril_vision.identity.contracts import (
    CandidateEvidence,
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
    tenant_id: str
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


@dataclass(frozen=True, slots=True)
class _ObservationEvidence:
    """The inline evidence admitted to one native request."""

    pipeline_probability: float
    vector_similarity_midpoint: float
    candidates: tuple[CandidateEvidence, ...]
    spatial: SpatialEvidence | None = None


_OBSERVATION_EVIDENCE = TypeAdapter(_ObservationEvidence)


@dataclass(frozen=True, slots=True)
class _SpatialWindow:
    point: _GeoPoint
    accuracy_meters: float


@dataclass(frozen=True, slots=True)
class _SelectedIdentity:
    entity_id: str | None
    native_id: int | None
    probability_label: str | None


class _CalibratedPostgresProvider:
    """Own one admitted observation and lazily prepare its H3 candidate domain."""

    __slots__ = (
        "_candidate_lock",
        "_candidates",
        "_config",
        "_evidence",
        "_h3",
        "_licorne",
        "_spatial",
        "_wire",
    )

    def __init__(
        self,
        licorne: _LicorneModule,
        config: IdentityResolutionConfig,
        payload: bytes,
    ) -> None:
        self._licorne = licorne
        self._config = config
        self._wire = payload
        self._evidence = self._parse_observation(payload)
        self._h3 = licorne.H3CandidateIndex(
            config.h3_resolution, config.h3_ring_size
        )
        self._spatial = self._spatial_window(self._evidence.spatial)
        self._candidate_lock = Lock()
        self._candidates: tuple[CandidateEvidence, ...] | None = None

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
            group: list[_Candidate] = []
            for candidate in self._candidate_domain(observation):
                entity_id = candidate.entity_id
                if not entity_id:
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
            admitted = self._candidate_domain(observation)
            if not domain:
                continue
            payload = self._evidence
            evidence = {
                self._candidate_key(item.entity_id): item for item in admitted
            }
            pipeline_probability = _bounded_probability(
                payload.pipeline_probability,
                self._config.probability_epsilon,
            )
            midpoint = _finite_float(
                payload.vector_similarity_midpoint,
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
                    None if item is None else item.similarity, -1.0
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

    @property
    def admitted_candidates(self) -> tuple[CandidateEvidence, ...]:
        """Return the domain prepared by the native evidence callbacks."""
        return self._candidates or ()

    def h3_cell(self) -> int | None:
        """Report the same bounded point used for native candidate gating."""
        spatial = self._spatial
        return (
            int(self._h3.cell(spatial.point)) if spatial is not None else None
        )

    def _candidate_domain(
        self, observation: _Observation
    ) -> tuple[CandidateEvidence, ...]:
        """Bind both native callbacks to the same observation and gated domain."""
        observed = observation.payload
        if observed is None:
            raise IdentityResolutionError(
                "LI-ESKG observations require inline evidence"
            )
        if observed != self._wire:
            raise IdentityResolutionError(
                "Native callback did not match admitted LI-ESKG observation evidence"
            )
        with self._candidate_lock:
            if self._candidates is None:
                self._candidates = self._spatially_gated()
            return self._candidates

    def _spatially_gated(self) -> tuple[CandidateEvidence, ...]:
        """Query request-local H3 keys while retaining candidates without location."""
        candidates = self._evidence.candidates
        spatial = self._spatial
        if spatial is None:
            return candidates

        keyed: dict[int, CandidateEvidence] = {}
        candidates_without_location: list[CandidateEvidence] = []
        try:
            for candidate in candidates:
                if not candidate.entity_id:
                    continue
                window = self._spatial_window(candidate.spatial)
                if window is None:
                    candidates_without_location.append(candidate)
                    continue

                spatial_key = _stable_u64("h3", candidate.entity_id)
                # Track the key before calling native code in case it writes then fails.
                keyed[spatial_key] = candidate
                self._h3.register(
                    spatial_key, window.point, window.accuracy_meters
                )

            allowed = set(
                self._h3.query(spatial.point, spatial.accuracy_meters)
            )
        finally:
            for spatial_key in keyed:
                self._h3.remove(spatial_key)

        candidates_without_location.extend(
            candidate for key, candidate in keyed.items() if key in allowed
        )
        return tuple(candidates_without_location)

    def _spatial_window(
        self, value: SpatialEvidence | None
    ) -> _SpatialWindow | None:
        if value is None or not (
            -90.0 <= value.latitude <= 90.0
            and -180.0 <= value.longitude <= 180.0
        ):
            return None
        try:
            point = self._licorne.GeoPoint(value.latitude, value.longitude)
        except ValueError:
            return None
        return _SpatialWindow(
            point, max(0.0, _finite_float(value.accuracy_meters, 0.0))
        )

    def _candidate_key(self, entity_id: str) -> str:
        return f"known:{self._config.postgres_backend_id}:{entity_id}"

    @staticmethod
    def _domain_key(candidate: _Candidate) -> str:
        identity_id = candidate.identity_id
        if identity_id is not None:
            return f"identity:{identity_id}"
        return f"known:{candidate.backend}:{candidate.key}"

    @staticmethod
    def _parse_observation(payload: bytes) -> _ObservationEvidence:
        try:
            return _OBSERVATION_EVIDENCE.validate_json(payload, strict=True)
        except ValidationError:
            raise IdentityResolutionError(
                "Invalid LI-ESKG observation evidence"
            ) from None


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

            payload = self._payload(request)
            provider = _CalibratedPostgresProvider(
                self._licorne, self._config, payload
            )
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
                    payload,
                )

                ticket = resolver.submit(
                    observation, tenant_id=request.tenant_id
                )
                resolver.flush(tenant_id=request.tenant_id)
                async with asyncio.timeout(self._config.result_timeout_seconds):
                    resolution, version = await self._receive_resolution(
                        resolver, ticket, request.tenant_id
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
        resolver: _AsyncResolver, ticket: int, tenant_id: str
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
        if batch.tenant_id != tenant_id:
            raise IdentityResolutionError("LI-ESKG result tenant mismatch")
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
        midpoint = request.vector_similarity_midpoint
        return orjson.dumps(
            _ObservationEvidence(
                pipeline_probability=request.pipeline_probability,
                vector_similarity_midpoint=(
                    midpoint
                    if midpoint is not None
                    else self._config.vector_similarity_midpoint
                ),
                candidates=request.candidates,
                spatial=request.spatial,
            )
        )

    def _decision(
        self,
        request: ResolutionRequest,
        provider: _CalibratedPostgresProvider,
        resolution: _NativeResolution,
        final_version: int | None,
        observation_id: int,
    ) -> ResolutionDecision:
        selection = self._select_identity(
            request, resolution, provider.admitted_candidates
        )
        probabilities = _native_probabilities(resolution.probabilities)
        selected_probability = next(
            (
                probability
                for label, probability in probabilities
                if label == selection.probability_label
            ),
            None,
        )
        return ResolutionDecision(
            entity_id=selection.entity_id,
            action=str(resolution.action),
            licorne_identity_id=selection.native_id,
            observation_id=observation_id,
            decision_id=int(resolution.decision_id),
            inference_id=int(resolution.inference_id),
            probabilities=probabilities,
            selected_probability=selected_probability,
            created_identity=bool(resolution.created_identity),
            final_version=(
                int(final_version) if final_version is not None else None
            ),
            h3_cell=provider.h3_cell(),
            iterations=int(resolution.iterations),
            residual=float(resolution.residual),
            exact=bool(resolution.exact),
        )

    def _select_identity(
        self,
        request: ResolutionRequest,
        resolution: _NativeResolution,
        candidates: tuple[CandidateEvidence, ...],
    ) -> _SelectedIdentity:
        """Resolve the winning hypothesis against the exact admitted domain."""
        reference = resolution.host_reference
        if reference is not None:
            backend, key, snapshot = reference
            if (backend, snapshot) != (
                self._config.postgres_backend_id,
                self._config.host_snapshot,
            ):
                raise IdentityResolutionError(
                    "Native host reference lacks authorized evidence"
                )
            match = next(
                (
                    candidate
                    for candidate in candidates
                    if candidate.entity_id == key
                ),
                None,
            )
            if not key or match is None:
                raise IdentityResolutionError(
                    "Native identity lacks authorized evidence"
                )
            return _SelectedIdentity(
                key, match.licorne_identity_id, f"known:{backend}:{key}"
            )

        native_id = resolution.identity_id
        if native_id is None:
            label = "noise" if resolution.action == "reject_noise" else None
            return _SelectedIdentity(None, None, label)

        if resolution.created_identity:
            stable_id = (
                _stable_u64(request.tenant_id, request.observation_key)
                & ((1 << 63) - 1)
                or 1
            )
            instance = scoped_instance_id(f"licorne_{stable_id:016x}")
            return _SelectedIdentity(instance, stable_id, "new")

        for candidate in reversed(candidates):
            if (
                candidate.licorne_identity_id == native_id
                and candidate.entity_id
            ):
                return _SelectedIdentity(
                    candidate.entity_id, native_id, f"identity:{native_id}"
                )
        raise IdentityResolutionError(
            "Native identity lacks authorized evidence"
        )


def _native_probabilities(
    results: Sequence[tuple[str, float]],
) -> tuple[tuple[str, float], ...]:
    """Reject out-of-domain native scores before exposing inference metadata."""
    probabilities: list[tuple[str, float]] = []
    for label, raw in results:
        probability = float(raw)
        if not 0.0 <= probability <= 1.0:
            raise IdentityResolutionError(
                "Native probability must be within [0.0, 1.0]"
            )
        probabilities.append((str(label), probability))
    return tuple(probabilities)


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


class H3Projection:
    """Reuse the native cell encoder per resolution without registering identities."""

    def __init__(self) -> None:
        module = _load_licorne()
        if not isinstance(module, _LicorneModule):
            raise IdentityResolutionError("H3 backend unavailable")
        self._native = module
        self._indices: dict[int, _H3CandidateIndex] = {}

    def __call__(
        self, latitude: float, longitude: float, resolution: int
    ) -> str:
        """Return the canonical hexadecimal cell at the requested resolution."""
        index = self._indices.get(resolution)
        if index is None:
            index = self._native.H3CandidateIndex(resolution, 1)
            self._indices[resolution] = index
        point = self._native.GeoPoint(latitude, longitude)
        return format(index.cell(point), "x")
