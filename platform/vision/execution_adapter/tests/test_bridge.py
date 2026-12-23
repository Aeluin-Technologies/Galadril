"""Contract tests for the owner-directed Ray execution bridge."""

from __future__ import annotations

import io
import unittest

from galadril_execution_adapter.ray_backend import (
    ActorLocator,
    BackendUnavailable,
    RayActor,
    RayBridge,
    TerminationEvidence,
)
from galadril_execution_adapter.wire import (
    Ack,
    BeginExecution,
    Destroy,
    Error,
    Execute,
    IdentityResult,
    Inspect,
    Load,
    Pending,
    PollExecution,
    RayActorIdentity,
    Reconcile,
    Resources,
    Result,
    Start,
    StartRecoverable,
    Status,
    StatusResult,
    WireError,
    serve,
)
from galadril_execution_adapter.worker import WorkerFactory
from pydantic import JsonValue
from ray.exceptions import (
    ActorDiedError,
    GetTimeoutError,
    PendingCallsLimitExceeded,
)

_IDENTITY = RayActorIdentity(session="session-a", job="job-a", actor="actor-a")
_TEST_RESOURCES = Resources(
    cpu_millis=1000, memory_bytes=1024, gpu_millis=0, vram_bytes=0
)


class FakeActor:
    """Models completed, uncertain, and unavailable physical work."""

    def __init__(self) -> None:
        self.started = True
        self.completed = True
        self.drain_available = True
        self.identity = _IDENTITY
        self.outcome_unknown = False
        self.stopped = False
        self.terminate_calls = 0
        self.models: list[str] = []
        self.nonce: str | None = None
        self.pending: tuple[str, dict[str, JsonValue]] | None = None

    def ready(self) -> bool:
        return self.started

    def identify(self, nonce: str) -> RayActorIdentity | None:
        return self.identity if nonce == self.nonce else None

    def load(self, model: str) -> None:
        self.models.append(model)

    def execute(
        self, entrypoint: str, payload: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        if self.outcome_unknown:
            raise BackendUnavailable("Unknown operation outcome")
        return {"entrypoint": entrypoint, **payload}

    def begin(self, entrypoint: str, payload: dict[str, JsonValue]) -> None:
        self.pending = (entrypoint, payload)

    def poll(self) -> dict[str, JsonValue] | None:
        if self.pending is None or not self.completed:
            return None
        entrypoint, payload = self.pending
        self.pending = None
        return self.execute(entrypoint, payload)

    def terminate(self) -> TerminationEvidence:
        self.terminate_calls += 1
        if not self.drain_available:
            return TerminationEvidence.DRAIN_UNCONFIRMED
        self.stopped = self.completed
        if self.stopped:
            return TerminationEvidence.STOP_CONFIRMED
        return TerminationEvidence.STOP_UNCONFIRMED


class FakeFactory:
    """Captures placement selected by the Rust control plane."""

    def __init__(self) -> None:
        self.actor = FakeActor()
        self.placement: list[Resources] = []
        self.locator: ActorLocator | None = None

    def start(
        self,
        resources: Resources,
        _factory: WorkerFactory,
        locator: ActorLocator | None,
        /,
    ) -> FakeActor:
        self.placement.append(resources)
        self.locator = locator
        self.actor.nonce = None if locator is None else locator.nonce
        return self.actor

    def recover(self, locator: ActorLocator) -> FakeActor | None:
        if (
            self.locator is None
            or self.locator.worker != locator.worker
            or self.actor.stopped
        ):
            return None
        return self.actor


class EmptyWorker:
    """Represents an operator-bound worker profile."""

    def load(self, model: str) -> None:
        return None

    def execute(
        self, entrypoint: str, payload: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        return payload

    def drain(self) -> None:
        return None


class RayBridgeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.factory = FakeFactory()
        self.bridge = RayBridge(
            self.factory, {"cpu": EmptyWorker}, max_workers=1
        )

    def start(self) -> None:
        self.assertEqual(
            self.bridge.dispatch(
                Start(
                    type="start",
                    worker="w1",
                    profile="cpu",
                    resources=_TEST_RESOURCES,
                )
            ),
            Ack(),
        )

    def test_owner_controls_actor_lifecycle(self) -> None:
        self.start()
        self.assertEqual(self.factory.placement, [_TEST_RESOURCES])
        self.assertEqual(
            self.bridge.dispatch(
                Load(type="load", worker="w1", model="model.v1")
            ),
            Ack(),
        )
        self.assertEqual(
            self.bridge.dispatch(
                Execute(
                    type="execute",
                    worker="w1",
                    entrypoint="predict",
                    input={"batch": 1},
                )
            ),
            Result(output={"entrypoint": "predict", "batch": 1}),
        )
        self.assertEqual(self.factory.actor.models, ["model.v1"])
        self.assertEqual(
            self.bridge.dispatch(Destroy(type="destroy", worker="w1")), Ack()
        )
        self.assertTrue(self.factory.actor.stopped)
        self.assertEqual(
            self.bridge.dispatch(Status(type="status", worker="w1")),
            StatusResult(state="absent"),
        )
        self.assertEqual(
            self.bridge.dispatch(Destroy(type="destroy", worker="w1")), Ack()
        )
        self.assertEqual(self.factory.actor.terminate_calls, 1)

    def test_uncertain_termination_keeps_lease_and_prevents_reuse(self) -> None:
        self.start()
        self.factory.actor.completed = False
        self.assertEqual(
            self.bridge.dispatch(Destroy(type="destroy", worker="w1")),
            Error(code="termination_unconfirmed"),
        )
        self.assertEqual(
            self.bridge.dispatch(Status(type="status", worker="w1")),
            StatusResult(state="unknown"),
        )
        self.assertEqual(
            self.bridge.dispatch(
                Execute(
                    type="execute", worker="w1", entrypoint="predict", input={}
                )
            ),
            Error(code="invalid_state"),
        )
        self.assertEqual(
            self.bridge.dispatch(
                Start(
                    type="start",
                    worker="w2",
                    profile="cpu",
                    resources=_TEST_RESOURCES,
                )
            ),
            Error(code="worker_busy"),
        )
        self.factory.actor.completed = True
        self.assertEqual(
            self.bridge.dispatch(Destroy(type="destroy", worker="w1")), Ack()
        )
        self.assertEqual(self.factory.actor.terminate_calls, 2)

    def test_pending_startup_can_be_rechecked_without_submitting_work(
        self,
    ) -> None:
        self.factory.actor.started = False
        self.assertEqual(
            self.bridge.dispatch(
                Start(
                    type="start",
                    worker="w1",
                    profile="cpu",
                    resources=_TEST_RESOURCES,
                )
            ),
            Error(code="unavailable"),
        )
        self.assertEqual(
            self.bridge.dispatch(Status(type="status", worker="w1")),
            StatusResult(state="unknown"),
        )
        self.factory.actor.started = True
        self.assertEqual(
            self.bridge.dispatch(Status(type="status", worker="w1")),
            StatusResult(state="ready"),
        )

    def test_confirmed_stop_history_is_bounded_and_eviction_returns_unknown(
        self,
    ) -> None:
        self.start()
        self.assertEqual(
            self.bridge.dispatch(Destroy(type="destroy", worker="w1")), Ack()
        )
        self.assertEqual(
            self.bridge.dispatch(
                Start(
                    type="start",
                    worker="w2",
                    profile="cpu",
                    resources=_TEST_RESOURCES,
                )
            ),
            Ack(),
        )
        self.assertEqual(
            self.bridge.dispatch(Destroy(type="destroy", worker="w2")), Ack()
        )
        self.assertEqual(
            self.bridge.dispatch(Status(type="status", worker="w1")),
            StatusResult(state="unknown"),
        )
        self.assertEqual(
            self.bridge.dispatch(Status(type="status", worker="w2")),
            StatusResult(state="absent"),
        )

    def test_lost_execution_outcome_quarantines_even_when_actor_is_reachable(
        self,
    ) -> None:
        self.start()
        self.factory.actor.outcome_unknown = True
        invocation = Execute(
            type="execute", worker="w1", entrypoint="predict", input={}
        )
        self.assertEqual(
            self.bridge.dispatch(invocation), Error(code="unavailable")
        )
        self.factory.actor.outcome_unknown = False
        self.assertEqual(
            self.bridge.dispatch(Status(type="status", worker="w1")),
            StatusResult(state="unknown"),
        )
        self.assertEqual(
            self.bridge.dispatch(invocation), Error(code="invalid_state")
        )
        self.assertEqual(
            self.bridge.dispatch(Destroy(type="destroy", worker="w1")), Ack()
        )

    def test_unknown_profile_and_vram_do_not_start_actors(self) -> None:
        self.assertEqual(
            self.bridge.dispatch(
                Start(
                    type="start",
                    worker="w1",
                    profile="untrusted/module",
                    resources=_TEST_RESOURCES,
                )
            ),
            Error(code="unknown_profile"),
        )
        self.assertEqual(
            self.bridge.dispatch(
                Start(
                    type="start",
                    worker="w1",
                    profile="cpu",
                    resources=Resources(
                        cpu_millis=1000,
                        memory_bytes=1024,
                        gpu_millis=1000,
                        vram_bytes=1024,
                    ),
                )
            ),
            Error(code="invalid_request"),
        )
        self.assertEqual(self.factory.placement, [])
        self.assertEqual(
            self.bridge.dispatch(Status(type="status", worker="w1")),
            StatusResult(state="unknown"),
        )

    def test_invalid_gpu_requirements_do_not_create_workers(self) -> None:
        for gpu_millis, vram_bytes in (
            (500, 0),
            (1500, 0),
            (1000, 1024),
            (100_000_000_000_001_000, 0),
            (18_446_744_073_709_551_000, 0),
        ):
            with self.subTest(gpu_millis=gpu_millis, vram_bytes=vram_bytes):
                resources = Resources(
                    cpu_millis=1000,
                    memory_bytes=1024,
                    gpu_millis=gpu_millis,
                    vram_bytes=vram_bytes,
                )
                for operation in (
                    Start(
                        type="start",
                        worker="w1",
                        profile="cpu",
                        resources=resources,
                    ),
                    StartRecoverable(
                        type="start_recoverable",
                        worker="w1",
                        nonce="nonce-1",
                        profile="cpu",
                        resources=resources,
                    ),
                ):
                    with self.subTest(operation=operation.type):
                        factory = FakeFactory()
                        bridge = RayBridge(
                            factory, {"cpu": EmptyWorker}, max_workers=1
                        )
                        self.assertEqual(
                            bridge.dispatch(operation),
                            Error(code="invalid_request"),
                        )
                        self.assertEqual(factory.placement, [])
                        self.assertEqual(
                            bridge.dispatch(
                                Start(
                                    type="start",
                                    worker="w1",
                                    profile="cpu",
                                    resources=_TEST_RESOURCES,
                                )
                            ),
                            Ack(),
                        )

    def test_operator_profile_keeps_whole_device_placement(self) -> None:
        resources = Resources(
            cpu_millis=1000, memory_bytes=1024, gpu_millis=2000, vram_bytes=0
        )
        self.assertEqual(
            self.bridge.dispatch(
                StartRecoverable(
                    type="start_recoverable",
                    worker="w1",
                    nonce="nonce-1",
                    profile="cpu",
                    resources=resources,
                )
            ),
            IdentityResult(identity=_IDENTITY),
        )
        self.assertEqual(self.factory.placement, [resources])

    def test_deferred_execution_is_single_flight_and_reusable_only_after_settlement(
        self,
    ) -> None:
        self.start()
        self.factory.actor.completed = False
        begin = BeginExecution(
            type="begin_execution",
            worker="w1",
            entrypoint="predict",
            input={"batch": 1},
        )
        poll = PollExecution(type="poll_execution", worker="w1")
        self.assertEqual(self.bridge.dispatch(begin), Ack())
        self.assertEqual(
            self.bridge.dispatch(begin), Error(code="invalid_state")
        )
        self.assertEqual(self.bridge.dispatch(poll), Pending())
        self.factory.actor.completed = True
        self.assertEqual(
            self.bridge.dispatch(poll),
            Result(output={"entrypoint": "predict", "batch": 1}),
        )
        self.assertEqual(
            self.bridge.dispatch(poll), Error(code="invalid_state")
        )
        self.assertEqual(self.bridge.dispatch(begin), Ack())

    def test_prepared_slot_uses_the_retained_handle_when_name_lookup_fails(
        self,
    ) -> None:
        worker, nonce = "w1", "nonce-1"
        self.factory.actor.started = False
        self.assertEqual(
            self.bridge.dispatch(
                StartRecoverable(
                    type="start_recoverable",
                    worker=worker,
                    nonce=nonce,
                    profile="cpu",
                    resources=_TEST_RESOURCES,
                )
            ),
            Error(code="unavailable"),
        )
        self.factory.actor.started = True
        self.factory.locator = None
        self.assertEqual(
            self.bridge.dispatch(
                Inspect(type="inspect", worker=worker, nonce=nonce)
            ),
            IdentityResult(identity=_IDENTITY),
        )
        self.assertEqual(
            self.bridge.dispatch(
                Load(type="load", worker=worker, model="model.v1")
            ),
            Error(code="invalid_state"),
        )
        self.assertEqual(
            self.bridge.dispatch(
                Reconcile(
                    type="reconcile",
                    worker=worker,
                    nonce=nonce,
                    identity=_IDENTITY,
                )
            ),
            Ack(),
        )
        self.assertEqual(self.factory.actor.terminate_calls, 1)

    def test_stop_evidence_cannot_acknowledge_a_conflicting_locator(
        self,
    ) -> None:
        worker = "w1"
        original = Reconcile(
            type="reconcile",
            worker=worker,
            nonce="nonce-1",
            identity=_IDENTITY,
        )
        self.assertEqual(
            self.bridge.dispatch(
                StartRecoverable(
                    type="start_recoverable",
                    worker=worker,
                    nonce=original.nonce,
                    profile="cpu",
                    resources=_TEST_RESOURCES,
                )
            ),
            IdentityResult(identity=_IDENTITY),
        )
        self.assertEqual(self.bridge.dispatch(original), Ack())

        peer = FakeActor()
        peer.nonce = "nonce-2"
        self.factory.actor = peer
        self.factory.locator = ActorLocator(worker, peer.nonce)
        self.assertEqual(
            self.bridge.dispatch(
                Reconcile(
                    type="reconcile",
                    worker=worker,
                    nonce=peer.nonce,
                    identity=_IDENTITY,
                )
            ),
            Error(code="termination_unconfirmed"),
        )
        self.assertEqual(peer.terminate_calls, 0)
        self.assertEqual(self.bridge.dispatch(original), Ack())

    def test_unreachable_orphan_drain_does_not_block_independent_retirement(
        self,
    ) -> None:
        unavailable = self.factory.actor
        unavailable.nonce = "nonce-1"
        unavailable.drain_available = False
        unavailable.completed = False
        self.factory.locator = ActorLocator("orphan-1", unavailable.nonce)
        first = Reconcile(
            type="reconcile",
            worker="orphan-1",
            nonce=unavailable.nonce,
            identity=unavailable.identity,
        )
        self.assertEqual(
            self.bridge.dispatch(first), Error(code="termination_unconfirmed")
        )

        peer = FakeActor()
        peer.nonce = "nonce-2"
        peer.identity = RayActorIdentity(
            session="session-a", job="job-b", actor="actor-b"
        )
        self.factory.actor = peer
        self.factory.locator = ActorLocator("orphan-2", peer.nonce)
        self.assertEqual(
            self.bridge.dispatch(
                Reconcile(
                    type="reconcile",
                    worker="orphan-2",
                    nonce=peer.nonce,
                    identity=peer.identity,
                )
            ),
            Ack(),
        )
        self.assertTrue(peer.stopped)
        self.assertFalse(unavailable.stopped)
        self.assertEqual(
            self.bridge.dispatch(first), Error(code="termination_unconfirmed")
        )
        self.assertEqual(unavailable.terminate_calls, 1)

    def test_restart_retires_only_the_original_generation(self) -> None:
        start = StartRecoverable(
            type="start_recoverable",
            worker="w1",
            nonce="nonce-1",
            profile="cpu",
            resources=_TEST_RESOURCES,
        )
        self.assertEqual(
            self.bridge.dispatch(start), IdentityResult(identity=_IDENTITY)
        )
        replacement = RayBridge(
            self.factory, {"cpu": EmptyWorker}, max_workers=1
        )
        self.assertEqual(
            replacement.dispatch(
                Inspect(type="inspect", worker="w1", nonce="wrong")
            ),
            Error(code="unavailable"),
        )
        self.assertEqual(
            replacement.dispatch(
                Inspect(type="inspect", worker="w1", nonce="nonce-1")
            ),
            IdentityResult(identity=_IDENTITY),
        )
        mismatch = RayActorIdentity(
            session="other", job="job-a", actor="actor-a"
        )
        self.assertEqual(
            replacement.dispatch(
                Reconcile(
                    type="reconcile",
                    worker="w1",
                    nonce="nonce-1",
                    identity=mismatch,
                )
            ),
            Error(code="termination_unconfirmed"),
        )
        self.assertEqual(self.factory.actor.terminate_calls, 0)
        self.assertEqual(
            replacement.dispatch(
                Load(type="load", worker="w1", model="model.v1")
            ),
            Error(code="unknown_worker"),
        )

        self.factory.actor.completed = False
        retire = Reconcile(
            type="reconcile", worker="w1", nonce="nonce-1", identity=_IDENTITY
        )
        self.assertEqual(
            replacement.dispatch(retire), Error(code="termination_unconfirmed")
        )
        self.assertEqual(
            replacement.dispatch(
                Load(type="load", worker="w1", model="model.v1")
            ),
            Error(code="invalid_state"),
        )
        # A submitted stop must keep its exact reference even if the actor
        # can no longer be found by name.
        self.factory.locator = None
        self.factory.actor.completed = True
        self.assertEqual(replacement.dispatch(retire), Ack())
        self.assertEqual(replacement.dispatch(retire), Ack())
        self.assertEqual(self.factory.actor.terminate_calls, 2)

        restarted_again = RayBridge(
            self.factory, {"cpu": EmptyWorker}, max_workers=1
        )
        self.assertEqual(
            restarted_again.dispatch(retire),
            Error(code="termination_unconfirmed"),
        )


class _FakeRayMethod:
    def __init__(self, value: object, rejected: int = 0) -> None:
        self.value = value
        self.rejected = rejected
        self.submissions = 0

    def remote(self, *_args: object) -> object:
        self.submissions += 1
        if self.submissions <= self.rejected:
            raise PendingCallsLimitExceeded("Previous pending call")
        return self.value


class _FakeRayRuntime:
    def init(
        self,
        *,
        address: str | None,
        namespace: str,
        log_to_driver: bool,
        include_dashboard: bool | None = None,
    ) -> object:
        raise AssertionError("This fixture never starts a cluster")

    def get(self, ref: object, /, *, timeout: float) -> object:
        if isinstance(ref, Exception):
            raise ref
        return ref

    def wait(
        self, refs: list[object], /, *, timeout: float
    ) -> tuple[list[object], list[object]]:
        raise AssertionError("This fixture uses synchronous calls")

    def get_actor(self, name: str, *, namespace: str) -> object:
        raise AssertionError("This fixture owns the exact actor handle")

    def shutdown(self) -> None:
        raise AssertionError("This fixture never starts a cluster")


class _DelayedRuntime(_FakeRayRuntime):
    def __init__(self, expirations: int) -> None:
        self.expirations = expirations
        self.reference = object()
        self.result: object = {"value": 42}

    def wait(
        self, refs: list[object], /, *, timeout: float
    ) -> tuple[list[object], list[object]]:
        if refs != [self.reference] or timeout != 0:
            raise AssertionError("Expected a nonblocking wait on the same ref")
        return refs, []

    def get(self, ref: object, /, *, timeout: float) -> object:
        if ref is not self.reference:
            return super().get(ref, timeout=timeout)
        if self.expirations:
            self.expirations -= 1
            raise GetTimeoutError("Wait expired")
        return self.result


class _RetiringHandle:
    def __init__(
        self,
        exit_result: object,
        *,
        rejected_drains: int = 0,
        rejected_stops: int = 0,
    ) -> None:
        self.identify = _FakeRayMethod(_IDENTITY)
        self.execute = _FakeRayMethod(None)
        self.ready = _FakeRayMethod(_IDENTITY)
        self.drain = _FakeRayMethod(_IDENTITY, rejected_drains)
        self.stop = _FakeRayMethod(exit_result, rejected_stops)


class _RecoveryFactory:
    def __init__(self) -> None:
        exit_result = ActorDiedError()
        exit_result.actor_id = _IDENTITY.actor
        exit_result.error_msg = "INTENDED_USER_EXIT: exit_actor() is called."
        self.handle = _RetiringHandle(exit_result)
        self.runtime = _DelayedRuntime(1)
        self.runtime.result = _IDENTITY
        self.handle.drain.value = self.runtime.reference

    def start(
        self,
        resources: Resources,
        factory: WorkerFactory,
        locator: ActorLocator | None,
        /,
    ) -> RayActor:
        raise AssertionError("Reconciliation must never provision an actor")

    def recover(self, locator: ActorLocator) -> RayActor:
        return RayActor(self.handle, self.runtime, 1)


class RayNativeContractTest(unittest.TestCase):
    def test_recovered_actor_retains_accepted_drain_until_stop(self) -> None:
        factory = _RecoveryFactory()
        bridge = RayBridge(factory, {"cpu": EmptyWorker}, max_workers=1)
        retire = Reconcile(
            type="reconcile", worker="w1", nonce="nonce-1", identity=_IDENTITY
        )
        self.assertEqual(
            bridge.dispatch(retire), Error(code="termination_unconfirmed")
        )
        self.assertEqual(factory.handle.stop.submissions, 0)
        self.assertEqual(bridge.dispatch(retire), Ack())
        self.assertEqual(factory.handle.drain.submissions, 1)
        self.assertEqual(factory.handle.identify.submissions, 1)
        self.assertEqual(factory.handle.stop.submissions, 1)

    def test_expired_wait_never_resubmits_or_releases_an_execution(
        self,
    ) -> None:
        for expirations in range(5):
            with self.subTest(expirations=expirations):
                runtime = _DelayedRuntime(expirations)
                handle = _RetiringHandle(None)
                handle.execute.value = runtime.reference
                actor = RayActor(handle, runtime, 1)
                actor.begin("predict", {})
                for _ in range(expirations):
                    self.assertIsNone(actor.poll())
                    with self.assertRaises(BackendUnavailable):
                        actor.begin("predict", {})
                self.assertEqual(actor.poll(), {"value": 42})
                self.assertEqual(handle.execute.submissions, 1)

    def test_retirement_waits_for_execution_before_submitting_drain(
        self,
    ) -> None:
        runtime = _DelayedRuntime(1)
        handle = _RetiringHandle(None)
        handle.execute.value = runtime.reference
        actor = RayActor(handle, runtime, 1)
        actor.begin("predict", {})
        self.assertIs(actor.terminate(), TerminationEvidence.DRAIN_UNCONFIRMED)
        self.assertEqual(handle.drain.submissions, 0)
        self.assertIs(actor.terminate(), TerminationEvidence.STOP_UNCONFIRMED)
        self.assertEqual(handle.drain.submissions, 1)
        self.assertEqual(handle.execute.submissions, 1)

    def test_drain_timeout_reuses_the_accepted_reference(self) -> None:
        handle = _RetiringHandle(None)
        handle.drain.value = GetTimeoutError("Drain still pending")
        actor = RayActor(handle, _FakeRayRuntime(), 1)
        for _ in range(2):
            self.assertIs(actor.terminate(), TerminationEvidence.DRAIN_ACCEPTED)
        self.assertEqual(handle.drain.submissions, 1)
        self.assertEqual(handle.stop.submissions, 0)

    def test_blocking_timeout_retains_the_reference_for_retirement(
        self,
    ) -> None:
        runtime = _DelayedRuntime(2)
        handle = _RetiringHandle(None)
        handle.execute.value = runtime.reference
        actor = RayActor(handle, runtime, 1)
        with self.assertRaises(BackendUnavailable):
            actor.execute("predict", {})
        self.assertIs(actor.terminate(), TerminationEvidence.DRAIN_UNCONFIRMED)
        self.assertEqual(handle.drain.submissions, 0)
        self.assertIs(actor.terminate(), TerminationEvidence.STOP_UNCONFIRMED)
        self.assertEqual(handle.execute.submissions, 1)

    def test_retirement_retries_only_rejected_submissions(self) -> None:
        exit_result = ActorDiedError()
        exit_result.actor_id = _IDENTITY.actor
        exit_result.error_msg = "INTENDED_USER_EXIT: exit_actor() is called."
        handle = _RetiringHandle(
            exit_result, rejected_drains=1, rejected_stops=1
        )
        actor = RayActor(handle, _FakeRayRuntime(), 1)
        self.assertTrue(actor.ready())
        self.assertIs(actor.terminate(), TerminationEvidence.STOP_CONFIRMED)
        self.assertEqual(handle.drain.submissions, 2)
        self.assertEqual(handle.stop.submissions, 2)

    def test_pending_limit_from_result_does_not_resubmit_an_accepted_stop(
        self,
    ) -> None:
        handle = _RetiringHandle(PendingCallsLimitExceeded("Result failure"))
        actor = RayActor(handle, _FakeRayRuntime(), 1)
        self.assertTrue(actor.ready())
        self.assertIs(actor.terminate(), TerminationEvidence.STOP_UNCONFIRMED)
        self.assertIs(actor.terminate(), TerminationEvidence.STOP_UNCONFIRMED)
        self.assertEqual(handle.stop.submissions, 1)

    def test_pending_limit_retries_end_without_confirming_a_drain(self) -> None:
        handle = _RetiringHandle(None, rejected_drains=10)
        actor = RayActor(handle, _FakeRayRuntime(), 1)
        self.assertTrue(actor.ready())
        self.assertIs(actor.terminate(), TerminationEvidence.DRAIN_UNCONFIRMED)
        self.assertEqual(handle.drain.submissions, 4)
        self.assertEqual(handle.stop.submissions, 0)

    def test_pending_limit_does_not_spend_past_the_operation_budget(
        self,
    ) -> None:
        handle = _RetiringHandle(None, rejected_drains=10)
        actor = RayActor(handle, _FakeRayRuntime(), 0.0005)
        self.assertTrue(actor.ready())
        self.assertIs(actor.terminate(), TerminationEvidence.DRAIN_UNCONFIRMED)
        self.assertEqual(handle.drain.submissions, 1)
        self.assertEqual(handle.stop.submissions, 0)


class WireTest(unittest.TestCase):
    def test_unknown_fields_are_rejected_without_desynchronizing_valid_frames(
        self,
    ) -> None:
        source = io.BytesIO(
            b'{"version":1,"id":2,"operation":{"type":"status","worker":"w1","module":"x"}}\n'
            b'{"version":1,"id":3,"operation":{"type":"status","worker":"w1"}}\n'
        )
        sink = io.BytesIO()
        serve(source, sink, lambda _: StatusResult(state="unknown"))
        self.assertEqual(
            sink.getvalue(),
            b'{"version":1,"id":2,"outcome":{"type":"error","code":"invalid_request"}}\n'
            b'{"version":1,"id":3,"outcome":{"type":"status","state":"unknown"}}\n',
        )

    def test_wire_version_requires_an_integer_one(self) -> None:
        for version in (b"true", b"1.0", b"2"):
            frame = (
                b'{"version":'
                + version
                + b',"id":7,"operation":{"type":"status","worker":"w1"}}\n'
            )
            with self.subTest(version=version):
                with self.assertRaises(WireError):
                    serve(io.BytesIO(frame), io.BytesIO(), lambda _: Ack())

    def test_unframed_or_unrecognizable_request_closes_the_session(
        self,
    ) -> None:
        for frame in (b"{}", b"{}\n", b"a" * 100 + b"\n"):
            with self.subTest(frame=frame):
                with self.assertRaises(WireError):
                    serve(
                        io.BytesIO(frame),
                        io.BytesIO(),
                        lambda _: Ack(),
                        max_frame_bytes=32,
                    )


if __name__ == "__main__":
    unittest.main()
