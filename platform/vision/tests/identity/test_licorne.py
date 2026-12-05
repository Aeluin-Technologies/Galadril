"""Unit tests for the actor-local LI-ESKG integration boundary."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncGenerator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import Protocol, TypeGuard, runtime_checkable
from unittest.mock import patch

import orjson
import pytest
from galadril_ontology import GolDenied, GolEffect
from galadril_vision.common.config import IdentityResolutionConfig
from galadril_vision.identity.contracts import (
    CandidateEvidence,
    IdentityResolutionError,
    ResolutionRequest,
    SpatialEvidence,
)
from galadril_vision.identity.licorne import LicorneActorRuntime


def test_native_binding_is_packaged_with_identity_runtime() -> None:
    """Ensures Ray actors can import the native resolver from image runfiles."""
    runtime = LicorneActorRuntime(IdentityResolutionConfig())
    asyncio.run(runtime.close())


def test_incomplete_native_binding_is_rejected_before_use() -> None:
    with pytest.raises(IdentityResolutionError, match="native bindings"):
        LicorneActorRuntime(
            IdentityResolutionConfig(),
            licorne_module=SimpleNamespace(AsyncResolver=object()),
        )


class _Candidate:
    """Minimal native candidate shape used by the provider protocol."""

    def __init__(
        self,
        *,
        identity_id: int | None = None,
        backend: int | None = None,
        key: str | None = None,
    ) -> None:
        self.identity_id = identity_id
        self.backend = backend
        self.key = key

    @staticmethod
    def latent(identity_id: int) -> _Candidate:
        return _Candidate(identity_id=identity_id)

    @staticmethod
    def known(backend: int, key: str, snapshot: int) -> _Candidate:
        del snapshot
        return _Candidate(backend=backend, key=key)


class _H3Index:
    """Deterministic in-memory substitute for the native H3 index."""

    def __init__(self, resolution: int, ring_size: int) -> None:
        self.resolution = resolution
        self.ring_size = ring_size
        self.identities: set[int] = set()

    def register(
        self, identity_id: int, point: tuple[float, float], accuracy: float
    ) -> int:
        del point, accuracy
        self.identities.add(identity_id)
        return identity_id

    def query(self, point: tuple[float, float], accuracy: float) -> list[int]:
        del point, accuracy
        return list(self.identities)

    def remove(self, identity_id: int) -> bool:
        if identity_id not in self.identities:
            return False
        self.identities.remove(identity_id)
        return True

    def cell(self, point: tuple[float, float]) -> int:
        return int((point[0] + 90.0) * 1_000_000 + point[1] + 180.0)


@dataclass(slots=True)
class _FactorTable:
    variables: list[int]
    cardinalities: list[int]
    log_potentials: list[float]
    contributions: list[object] | None = None


@dataclass(slots=True)
class _ScoreContribution:
    value: float
    semantics: str
    provider_id: int
    model_version: int
    calibration_id: int
    validity_domain: str


class _Observation:
    def __init__(
        self,
        identifier: int,
        source: int,
        modality: int,
        event_time: int,
        payload: bytes,
    ) -> None:
        self.id = identifier
        self.source = source
        self.modality = modality
        self.event_time = event_time
        self.payload = payload


@dataclass(slots=True)
class _Resolution:
    action: str = "create"
    identity_id: int | None = 7
    host_reference: tuple[int, str, int] | None = None
    created_identity: bool = True
    probabilities: list[tuple[str, float]] = field(
        default_factory=lambda: [("new", 0.91), ("noise", 0.09)]
    )
    decision_id: int = 11
    inference_id: int = 12
    iterations: int = 1
    residual: float = 0.0
    exact: bool = True


@dataclass(slots=True)
class _Batch:
    tickets: list[int]
    resolutions: list[_Resolution]
    final_version: int | None = 13
    error: str | None = None
    tenant_id: str | None = None


class _AsyncResolver:
    """Queue-backed stand-in exercising runtime ticket correlation."""

    def __init__(self, **kwargs: object) -> None:
        self.providers = kwargs["providers"]
        tenant = kwargs["tenant_id"]
        assert isinstance(tenant, str)
        self.tenant_id = tenant
        self.closed = False
        self.close_calls = 0
        self.wait_calls = 0
        self._queue: asyncio.Queue[_Batch] = asyncio.Queue()
        self._ticket = 0

    def register_tenant(self, tenant_id: str, **kwargs: object) -> None:
        del tenant_id, kwargs

    def submit(self, observation: _Observation, *, tenant_id: str) -> int:
        del observation, tenant_id
        self._ticket += 1
        return self._ticket

    def flush(self, *, tenant_id: str) -> None:
        del tenant_id
        self._queue.put_nowait(_Batch([self._ticket], [_Resolution()]))

    async def next_result(self) -> _Batch:
        batch = await self._queue.get()
        return (
            replace(batch, tenant_id=self.tenant_id)
            if batch.tenant_id is None
            else batch
        )

    def close(self) -> None:
        self.close_calls += 1
        self.closed = True
        self._queue.put_nowait(_Batch([], []))

    async def wait_closed(self) -> None:
        self.wait_calls += 1


@runtime_checkable
class _NativeEvidenceProvider(Protocol):
    """Native callback surface exercised by the fixture resolver."""

    def generate_candidates(
        self, observations: list[_Observation], context: object
    ) -> list[list[_Candidate]]: ...

    def emit_factors(
        self,
        observations: list[_Observation],
        candidates: list[list[_Candidate]],
        context: object,
    ) -> list[_FactorTable]: ...


def _is_object_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


class _EvaluatingResolver(_AsyncResolver):
    """Runs the registered evidence callbacks before scheduling a fake result."""

    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)
        providers = self.providers
        assert _is_object_list(providers)
        (provider,) = providers
        assert isinstance(provider, _NativeEvidenceProvider)
        self.provider = provider
        self.observations: list[_Observation] = []
        self.candidates: list[list[_Candidate]] = []
        self.factors: list[_FactorTable] = []

    def submit(self, observation: _Observation, *, tenant_id: str) -> int:
        self.observations.append(observation)
        self.candidates = self.provider.generate_candidates(
            [observation], object()
        )
        self.factors = self.provider.emit_factors(
            [observation], self.candidates, object()
        )
        return super().submit(observation, tenant_id=tenant_id)


def _geo_point(latitude: float, longitude: float) -> tuple[float, float]:
    return latitude, longitude


def _licorne() -> SimpleNamespace:
    return SimpleNamespace(
        AsyncResolver=_AsyncResolver,
        Candidate=_Candidate,
        FactorTable=_FactorTable,
        GeoPoint=_geo_point,
        H3CandidateIndex=_H3Index,
        Observation=_Observation,
        ScoreContribution=_ScoreContribution,
    )


@pytest.mark.anyio
@pytest.mark.parametrize("phase", ["submit", "flush"])
@pytest.mark.usefixtures("admitted_native_transport")
async def test_releases_native_generation_once_on_initialization_failure(
    phase: str,
) -> None:
    generations: list[_AsyncResolver] = []
    held = False

    @asynccontextmanager
    async def scope(
        *_effects: object, **_scope: object
    ) -> AsyncGenerator[tuple[str, ...]]:
        nonlocal held
        held = True
        try:
            yield ("receipt",)
        finally:
            held = False

    class Resolver(_AsyncResolver):
        def __init__(self, **kwargs: object) -> None:
            super().__init__(**kwargs)
            generations.append(self)

        def submit(self, observation: _Observation, *, tenant_id: str) -> int:
            if phase == "submit" and len(generations) == 1:
                raise RuntimeError("native submit failed")
            return super().submit(observation, tenant_id=tenant_id)

        def flush(self, *, tenant_id: str) -> None:
            if phase == "flush" and len(generations) == 1:
                raise RuntimeError("native flush failed")
            super().flush(tenant_id=tenant_id)

        async def wait_closed(self) -> None:
            assert held, "native cleanup escaped the calculation permit"
            await super().wait_closed()

    module = _licorne()
    module.AsyncResolver = Resolver
    runtime = LicorneActorRuntime(
        IdentityResolutionConfig(result_timeout_seconds=1.0),
        licorne_module=module,
    )
    request = ResolutionRequest(
        tenant_id="tenant-a",
        observation_key="submission",
        source="source",
        modality="text",
        event_time_micros=1,
        pipeline_probability=0.9,
        candidates=(),
    )

    with patch(
        "galadril_vision.identity.licorne.protected_gol_effects", new=scope
    ):
        with pytest.raises(RuntimeError, match=f"native {phase} failed"):
            await runtime.resolve(request)
        (first,) = generations
        assert (first.close_calls, first.wait_calls) == (1, 1)

        await runtime.resolve(request)
        assert len(generations) == 2
        assert (generations[1].close_calls, generations[1].wait_calls) == (1, 1)

        await runtime.close()
        with pytest.raises(IdentityResolutionError, match="closed"):
            await runtime.resolve(request)
    assert not held


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_native_transport")
async def test_repeated_cancellation_waits_for_native_shutdown_inside_permit() -> (
    None
):
    polling = asyncio.Event()
    shutdown_started = asyncio.Event()
    complete_shutdown = asyncio.Event()
    shutdown_finished = asyncio.Event()
    permit_finished = asyncio.Event()

    @asynccontextmanager
    async def scope(
        *_effects: object, **_scope: object
    ) -> AsyncGenerator[tuple[str, ...]]:
        try:
            yield ("receipt",)
        finally:
            permit_finished.set()

    class Resolver(_AsyncResolver):
        async def next_result(self) -> _Batch:
            polling.set()
            await asyncio.Future[None]()
            raise AssertionError("Native polling resumed without cancellation")

        async def wait_closed(self) -> None:
            shutdown_started.set()
            await complete_shutdown.wait()
            assert not permit_finished.is_set()
            shutdown_finished.set()

    module = _licorne()
    module.AsyncResolver = Resolver
    runtime = LicorneActorRuntime(
        IdentityResolutionConfig(result_timeout_seconds=10.0),
        licorne_module=module,
    )
    request = ResolutionRequest(
        tenant_id="tenant-a",
        observation_key="cancellation",
        source="source",
        modality="text",
        event_time_micros=1,
        pipeline_probability=0.9,
        candidates=(),
    )

    with patch(
        "galadril_vision.identity.licorne.protected_gol_effects", new=scope
    ):
        task = asyncio.create_task(runtime.resolve(request))
        try:
            await asyncio.wait_for(polling.wait(), timeout=5)
            task.cancel()
            await asyncio.wait_for(shutdown_started.wait(), timeout=5)
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            assert not permit_finished.is_set()
        finally:
            complete_shutdown.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=5)

    assert shutdown_finished.is_set()
    assert permit_finished.is_set()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("batch", "reason"),
    [
        (_Batch([1], [], error="backend failure"), "result unavailable"),
        (_Batch([2], [_Resolution()]), "ticket mismatch"),
        (_Batch([1], []), "cardinality mismatch"),
        (_Batch([1], [_Resolution()], tenant_id="tenant-b"), "tenant mismatch"),
    ],
)
@pytest.mark.usefixtures("admitted_native_transport")
async def test_invalid_native_result_still_releases_its_generation(
    batch: _Batch,
    reason: str,
) -> None:
    generations: list[_AsyncResolver] = []

    class Resolver(_AsyncResolver):
        def __init__(self, **kwargs: object) -> None:
            super().__init__(**kwargs)
            generations.append(self)

        async def next_result(self) -> _Batch:
            return (
                replace(batch, tenant_id=self.tenant_id)
                if batch.tenant_id is None
                else batch
            )

    module = _licorne()
    module.AsyncResolver = Resolver
    runtime = LicorneActorRuntime(
        IdentityResolutionConfig(result_timeout_seconds=1.0),
        licorne_module=module,
    )
    request = ResolutionRequest(
        tenant_id="tenant-a",
        observation_key="malformed-result",
        source="source",
        modality="text",
        event_time_micros=1,
        pipeline_probability=0.9,
        candidates=(),
    )

    with pytest.raises(IdentityResolutionError, match=reason):
        await runtime.resolve(request)

    (generation,) = generations
    assert (generation.close_calls, generation.wait_calls) == (1, 1)


def _evidence_request(
    candidates: tuple[CandidateEvidence, ...],
    *,
    probability: float = 0.9,
    spatial: SpatialEvidence | None = None,
) -> ResolutionRequest:
    """Creates one typed actor request with named, bounded evidence."""
    return ResolutionRequest(
        tenant_id="tenant-a",
        observation_key="record-1",
        source="camera",
        modality="face",
        event_time_micros=1,
        pipeline_probability=probability,
        vector_similarity_midpoint=0.85,
        candidates=candidates,
        spatial=spatial,
    )


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_native_transport")
async def test_provider_preserves_identity_kind_and_emits_finite_evidence() -> (
    None
):
    """Exercises the evidence callbacks installed into the native resolver."""
    evaluated: list[_EvaluatingResolver] = []

    class Resolver(_EvaluatingResolver):
        def __init__(self, **kwargs: object) -> None:
            super().__init__(**kwargs)
            evaluated.append(self)

    module = _licorne()
    module.AsyncResolver = Resolver
    runtime = LicorneActorRuntime(
        IdentityResolutionConfig(), licorne_module=module
    )
    request = _evidence_request(
        (
            CandidateEvidence("person-linked", 0.95, licorne_identity_id=42),
            CandidateEvidence("person-host", 0.9),
        )
    )

    await runtime.resolve(request)
    await runtime.close()
    (resolver,) = evaluated
    (candidates,) = resolver.candidates
    (factor,) = resolver.factors

    assert [candidate.key for candidate in candidates] == [
        "person-linked",
        "person-host",
    ]
    assert factor.cardinalities == [4]
    assert len(factor.contributions or []) == 2
    assert factor.log_potentials[0] > factor.log_potentials[1]


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_native_transport")
@pytest.mark.parametrize(
    "candidate",
    [
        "missing candidate evidence",
        {"entity_id": "different", "similarity": 0.9},
    ],
)
async def test_provider_requires_the_admitted_observation_payload(
    candidate: object,
) -> None:
    """Reject native callbacks carrying altered or malformed inline evidence."""

    class InvalidObservation(_Observation):
        def __init__(
            self,
            identifier: int,
            source: int,
            modality: int,
            event_time: int,
            _payload: bytes,
        ) -> None:
            super().__init__(
                identifier,
                source,
                modality,
                event_time,
                orjson.dumps(
                    {
                        "pipeline_probability": 0.9,
                        "vector_similarity_midpoint": 0.85,
                        "candidates": [candidate],
                    }
                ),
            )

    module = _licorne()
    module.AsyncResolver = _EvaluatingResolver
    module.Observation = InvalidObservation
    runtime = LicorneActorRuntime(
        IdentityResolutionConfig(), licorne_module=module
    )

    with pytest.raises(IdentityResolutionError, match="observation evidence"):
        await runtime.resolve(_evidence_request(()))
    await runtime.close()


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_native_transport")
@pytest.mark.parametrize("uses_host_reference", [False, True])
async def test_native_decision_cannot_select_evidence_excluded_by_h3(
    uses_host_reference: bool,
) -> None:
    class Index(_H3Index):
        def query(
            self, point: tuple[float, float], accuracy: float
        ) -> list[int]:
            return []

    class Resolver(_EvaluatingResolver):
        def flush(self, *, tenant_id: str) -> None:
            assert tenant_id == "tenant-a"
            assert self.candidates == [[]]
            resolution = _Resolution(
                action="assign",
                identity_id=None if uses_host_reference else 41,
                host_reference=(1, "candidate", 0)
                if uses_host_reference
                else None,
                created_identity=False,
                probabilities=[
                    (
                        "known:1:candidate"
                        if uses_host_reference
                        else "identity:41",
                        0.8,
                    )
                ],
            )
            self._queue.put_nowait(_Batch([self._ticket], [resolution]))

    module = _licorne()
    module.H3CandidateIndex = Index
    module.AsyncResolver = Resolver
    runtime = LicorneActorRuntime(
        IdentityResolutionConfig(result_timeout_seconds=1.0),
        licorne_module=module,
    )
    request = _evidence_request(
        (CandidateEvidence("candidate", 0.95, 41, SpatialEvidence(40, -74)),),
        spatial=SpatialEvidence(51, 0),
    )

    try:
        with pytest.raises(
            IdentityResolutionError, match="authorized evidence"
        ):
            await runtime.resolve(request)
    finally:
        await runtime.close()


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_native_transport")
@pytest.mark.parametrize(
    ("latitude", "longitude", "valid"),
    [
        (90.0, -180.0, True),
        (-90.0, 180.0, True),
        (90.001, 0.0, False),
        (0.0, -180.001, False),
    ],
)
async def test_spatial_domain_is_prepared_once_at_wgs84_boundaries(
    latitude: float, longitude: float, valid: bool
) -> None:
    registrations: list[float] = []
    queries: list[float] = []
    evaluated: list[_EvaluatingResolver] = []

    class Index(_H3Index):
        def register(
            self, identity_id: int, point: tuple[float, float], accuracy: float
        ) -> int:
            registrations.append(accuracy)
            return super().register(identity_id, point, accuracy)

        def query(
            self, point: tuple[float, float], accuracy: float
        ) -> list[int]:
            queries.append(accuracy)
            return super().query(point, accuracy)

    class Resolver(_EvaluatingResolver):
        def __init__(self, **kwargs: object) -> None:
            super().__init__(**kwargs)
            evaluated.append(self)

    module = _licorne()
    module.H3CandidateIndex = Index
    module.AsyncResolver = Resolver
    runtime = LicorneActorRuntime(
        IdentityResolutionConfig(), licorne_module=module
    )
    request = _evidence_request(
        (
            CandidateEvidence("near", 0.95, spatial=SpatialEvidence(51, 0, -5)),
            CandidateEvidence("unknown-location", 0.9),
            CandidateEvidence(
                "invalid-location", 0.89, spatial=SpatialEvidence(91, 0)
            ),
        ),
        spatial=SpatialEvidence(latitude, longitude, -1.0),
    )

    try:
        decision = await runtime.resolve(request)
    finally:
        await runtime.close()

    assert registrations == ([0.0] if valid else [])
    assert queries == ([0.0] if valid else [])
    assert (decision.h3_cell is not None) is valid
    (resolver,) = evaluated
    (candidates,) = resolver.candidates
    (factor,) = resolver.factors
    expected_order = (
        ["unknown-location", "invalid-location", "near"]
        if valid
        else ["near", "unknown-location", "invalid-location"]
    )
    assert [candidate.key for candidate in candidates] == expected_order
    assert factor.cardinalities == [5]


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_native_transport")
@pytest.mark.parametrize(
    ("probability", "valid"),
    [
        (0.0, True),
        (1.0, True),
        (-0.01, False),
        (1.01, False),
        (float("nan"), False),
        (float("inf"), False),
    ],
)
async def test_native_probability_is_finite_and_bounded(
    probability: float, valid: bool
) -> None:
    class Resolver(_AsyncResolver):
        def flush(self, *, tenant_id: str) -> None:
            self._queue.put_nowait(
                _Batch(
                    [self._ticket],
                    [_Resolution(probabilities=[("new", probability)])],
                )
            )

    module = _licorne()
    module.AsyncResolver = Resolver
    runtime = LicorneActorRuntime(
        IdentityResolutionConfig(), licorne_module=module
    )
    request = _evidence_request(())

    try:
        if valid:
            result = await runtime.resolve(request)
            assert result.selected_probability == probability
        else:
            with pytest.raises(IdentityResolutionError, match="probability"):
                await runtime.resolve(request)
    finally:
        await runtime.close()


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_native_transport")
async def test_provider_releases_h3_keys_after_partial_registration_failure() -> (
    None
):
    registered: set[int] = set()

    class Index(_H3Index):
        def __init__(self, resolution: int, ring_size: int) -> None:
            super().__init__(resolution, ring_size)
            self.identities = registered

        def register(
            self,
            identity_id: int,
            point: tuple[float, float],
            accuracy: float,
        ) -> int:
            super().register(identity_id, point, accuracy)
            if len(registered) == 2:
                raise RuntimeError("H3 registration failed")
            return identity_id

    module = _licorne()
    module.AsyncResolver = _EvaluatingResolver
    module.H3CandidateIndex = Index
    runtime = LicorneActorRuntime(
        IdentityResolutionConfig(), licorne_module=module
    )
    spatial = SpatialEvidence(51.5, -0.1, 5.0)
    request = _evidence_request(
        (
            CandidateEvidence("first", 0.95, spatial=spatial),
            CandidateEvidence("second", 0.9, spatial=spatial),
        ),
        spatial=spatial,
    )

    with pytest.raises(RuntimeError, match="H3 registration failed"):
        await runtime.resolve(request)
    await runtime.close()
    assert registered == set()


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_native_transport")
async def test_native_state_is_not_reused_between_calculations() -> None:
    """Native caches must not retain evidence omitted by a later projection."""
    generations: list[_AsyncResolver] = []

    class Resolver(_AsyncResolver):
        def __init__(self, **kwargs: object) -> None:
            super().__init__(**kwargs)
            generations.append(self)

    module = _licorne()
    module.AsyncResolver = Resolver
    runtime = LicorneActorRuntime(
        IdentityResolutionConfig(result_timeout_seconds=1.0),
        licorne_module=module,
    )
    request = ResolutionRequest(
        tenant_id="tenant-a",
        observation_key="first",
        source="source",
        modality="text",
        event_time_micros=1,
        pipeline_probability=0.9,
        candidates=(),
    )
    first = await runtime.resolve(request)
    assert generations[-1].closed
    assert generations[-1].wait_calls == 1
    second = await runtime.resolve(replace(request, tenant_id="tenant-b"))
    assert first.entity_id != second.entity_id
    assert len(generations) == 2
    assert generations[-1].closed
    assert generations[-1].wait_calls == 1
    await runtime.close()


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_native_transport")
async def test_actor_runtime_correlates_native_decision_and_h3_cell() -> None:
    """Returns stable IDs and normalized durable decision metadata."""
    runtime = LicorneActorRuntime(
        IdentityResolutionConfig(result_timeout_seconds=1.0),
        licorne_module=_licorne(),
    )
    request = ResolutionRequest(
        tenant_id="tenant-1",
        observation_key="record-1:face:0",
        source="camera-1",
        modality="face",
        event_time_micros=1_000_000,
        pipeline_probability=0.9,
        candidates=(CandidateEvidence("candidate", 0.95),),
        spatial=SpatialEvidence(51.5074, -0.1278, 10.0),
    )

    decision = await runtime.resolve(request)
    await runtime.close()

    expected_id = 4_967_018_554_199_222_559

    assert decision.entity_id == f"licorne_{expected_id:016x}"
    assert decision.licorne_identity_id == expected_id
    assert decision.selected_probability == 0.91
    assert decision.h3_cell is not None
    assert decision.final_version == 13


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("host_reference", "identity", "action", "label", "accepted"),
    [
        ((1, "candidate", 0), None, "assign", "known:1:candidate", True),
        ((2, "candidate", 0), None, "assign", "known:1:candidate", False),
        ((1, "candidate", 1), None, "assign", "known:1:candidate", False),
        ((1, "unknown", 0), None, "assign", "known:1:unknown", False),
        (None, 41, "assign", "identity:41", True),
        (None, 43, "assign", "identity:43", False),
        (None, None, "reject_noise", "noise", True),
    ],
)
@pytest.mark.usefixtures("admitted_native_transport")
async def test_actor_runtime_binds_native_decision_to_candidate_domain(
    host_reference: tuple[int, str, int] | None,
    identity: int | None,
    action: str,
    label: str,
    accepted: bool,
) -> None:
    class Resolver(_EvaluatingResolver):
        def flush(self, *, tenant_id: str) -> None:
            decision = _Resolution(
                action=action,
                identity_id=identity,
                host_reference=host_reference,
                created_identity=False,
                probabilities=[(label, 0.8)],
            )
            self._queue.put_nowait(_Batch([self._ticket], [decision]))

    module = _licorne()
    module.AsyncResolver = Resolver
    runtime = LicorneActorRuntime(
        IdentityResolutionConfig(result_timeout_seconds=1.0),
        licorne_module=module,
    )
    request = ResolutionRequest(
        tenant_id="tenant-a",
        observation_key="record",
        source="source",
        modality="text",
        event_time_micros=1,
        pipeline_probability=0.9,
        candidates=(CandidateEvidence("candidate", 0.95, 41),),
    )

    try:
        if accepted:
            decision = await runtime.resolve(request)
            expected_entity = None if action == "reject_noise" else "candidate"
            assert decision.entity_id == expected_entity
            assert decision.selected_probability == 0.8
            assert decision.licorne_identity_id == (
                None if expected_entity is None else 41
            )
        else:
            with pytest.raises(
                IdentityResolutionError, match="authorized evidence"
            ):
                await runtime.resolve(request)
    finally:
        await runtime.close()


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_native_transport")
async def test_native_runtime_creates_when_h3_excludes_far_candidate() -> None:
    """Exercises the compiled LI-ESKG scheduler and H3 candidate gate."""
    runtime = LicorneActorRuntime(
        IdentityResolutionConfig(
            max_batch_latency_ms=1,
            result_timeout_seconds=2.0,
        ),
    )
    request = ResolutionRequest(
        tenant_id="native-h3-test",
        observation_key="record-1:face:0",
        source="camera-1",
        modality="face",
        event_time_micros=1_000_000,
        pipeline_probability=0.99,
        candidates=(
            CandidateEvidence(
                "new-york-person",
                0.99,
                spatial=SpatialEvidence(40.7128, -74.0060, 10.0),
            ),
        ),
        spatial=SpatialEvidence(51.5074, -0.1278, 10.0),
    )

    try:
        decision = await runtime.resolve(request)
    finally:
        await runtime.close()

    assert decision.action == "create"
    assert decision.created_identity is True
    assert decision.h3_cell is not None


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_native_transport")
async def test_probability_and_identifier_boundaries_are_strict() -> None:
    """Rejects invalid calibration inputs and keeps native IDs replay-stable."""
    observed: list[_Observation] = []

    class Resolver(_EvaluatingResolver):
        def submit(self, observation: _Observation, *, tenant_id: str) -> int:
            observed.append(observation)
            return super().submit(observation, tenant_id=tenant_id)

    module = _licorne()
    module.AsyncResolver = Resolver
    runtime = LicorneActorRuntime(
        IdentityResolutionConfig(), licorne_module=module
    )
    candidates = (CandidateEvidence("person", 0.95),)
    request = _evidence_request(candidates)

    await runtime.resolve(request)
    await runtime.resolve(request)
    await runtime.resolve(replace(request, observation_key="record-2"))
    with pytest.raises(ValueError, match="probability"):
        await runtime.resolve(replace(request, pipeline_probability=1.1))
    await runtime.close()

    first, replay, other, rejected = observed
    assert first.id == replay.id == rejected.id
    assert first.id != other.id
    assert 0 < first.modality <= 2**32 - 1


@pytest.fixture
def anyio_backend() -> str:
    """Runs async contracts on the production asyncio backend."""
    return "asyncio"


@pytest.mark.anyio
async def test_missing_state_admission_does_not_initialize_native_ledger() -> (
    None
):
    class Resolver(_AsyncResolver):
        def __init__(self, **_kwargs: object) -> None:
            raise AssertionError("Native resolver opened before admission")

    module = _licorne()
    module.AsyncResolver = Resolver
    runtime = LicorneActorRuntime(
        IdentityResolutionConfig(result_timeout_seconds=1.0),
        licorne_module=module,
    )
    request = ResolutionRequest(
        tenant_id="tenant-1",
        observation_key="observation",
        source="sensor",
        modality="text",
        event_time_micros=1,
        pipeline_probability=0.8,
        candidates=(),
    )
    try:
        with pytest.raises(GolDenied):
            await runtime.resolve(request)
    finally:
        await runtime.close()


@asynccontextmanager
async def _unit_batch(
    effects: tuple[GolEffect, ...], **_kwargs: object
) -> AsyncGenerator[tuple[str, ...]]:
    """The native unit adapter exercises I/O ordering independently of policy engines."""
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


@pytest.fixture
def admitted_native_transport() -> Iterator[None]:
    """Keeps native callback assertions separate from the real denial test."""
    with (
        patch(
            "galadril_vision.identity.licorne.protected_gol_effects",
            new=_unit_batch,
        ),
        patch(
            "galadril_vision.identity.licorne.make_gol_state_effect",
            new=_unit_state_effect,
        ),
        patch(
            "galadril_vision.identity.licorne.scoped_instance_id",
            side_effect=str,
        ),
    ):
        yield


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_native_transport")
async def test_native_ledger_io_and_results_remain_inside_the_live_effect_scope() -> (
    None
):
    """Native background polling cannot outlive the admitted calculation."""
    held = False

    @asynccontextmanager
    async def scope(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[tuple[str, ...]]:
        nonlocal held
        held = True
        try:
            yield ("read-receipt", "write-receipt")
        finally:
            held = False

    class Resolver(_AsyncResolver):
        def __init__(self, **kwargs: object) -> None:
            assert held, "Native ledger escaped its live permit"
            super().__init__(**kwargs)

        async def wait_closed(self) -> None:
            assert held, "Native shutdown escaped its live permit"
            await super().wait_closed()

        async def next_result(self) -> _Batch:
            assert held, "Native result escaped its live permit"
            return await super().next_result()

    module = _licorne()
    module.AsyncResolver = Resolver
    runtime = LicorneActorRuntime(
        IdentityResolutionConfig(result_timeout_seconds=1.0),
        licorne_module=module,
    )
    request = ResolutionRequest(
        tenant_id="tenant-a",
        observation_key="record",
        source="source",
        modality="text",
        event_time_micros=1,
        pipeline_probability=0.9,
        candidates=(),
    )
    with (
        patch(
            "galadril_vision.identity.licorne.protected_gol_effects",
            new=scope,
            create=True,
        ),
        patch(
            "galadril_vision.identity.licorne.make_gol_state_effect",
            return_value=object(),
            create=True,
        ),
    ):
        try:
            await runtime.resolve(request)
        finally:
            await runtime.close()
    assert not held


if __name__ == "__main__":
    raise SystemExit(
        pytest.main([__file__, "--import-mode=importlib", *sys.argv[1:]])
    )
