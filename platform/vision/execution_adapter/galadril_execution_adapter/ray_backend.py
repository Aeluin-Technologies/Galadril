"""Translate Vision execution commands into public Ray Core actor calls."""

from __future__ import annotations

import math
import sys
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from enum import Enum
from time import monotonic, sleep
from typing import Literal, Protocol, runtime_checkable
from urllib.parse import urlsplit

import ray
from pydantic import JsonValue, ValidationError
from ray import get_runtime_context
from ray.actor import exit_actor
from ray.exceptions import (
    ActorDiedError,
    GetTimeoutError,
    PendingCallsLimitExceeded,
    RayTaskError,
)

from .wire import (
    DEFAULT_FRAME_BYTES,
    Ack,
    BeginExecution,
    Destroy,
    Error,
    Execute,
    IdentityResult,
    Inspect,
    Load,
    Operation,
    Outcome,
    Pending,
    PollExecution,
    RayActorIdentity,
    Reconcile,
    Resources,
    Result,
    Start,
    StartRecoverable,
    StatusResult,
    protocol_stdout,
    serve,
)
from .worker import WorkerFactory

_GPU_MILLIUNITS = 1000
# Ray 2.59 limits the logical capacity advertised by any one node.
_MAX_RAY_GPU_QUANTITY = 100_000_000_000_000
_PENDING_SUBMISSION_BACKOFF = (0.001, 0.004, 0.016)


class WorkerFailure(Exception):
    """The worker finished the operation with a scientific or validation error."""


class BackendUnavailable(Exception):
    """Ray could not prove an operation completed."""


@dataclass(frozen=True, slots=True)
class ActorLocator:
    """Trusted generation and its unique journaled creation nonce."""

    worker: str
    nonce: str

    def name(self) -> str:
        """Derive the only Ray name used to locate this generation."""
        return f"vision-worker-{self.worker}"


class TerminationEvidence(Enum):
    """What the driver could establish during an exact actor retirement."""

    DRAIN_UNCONFIRMED = "drain_unconfirmed"
    DRAIN_ACCEPTED = "drain_accepted"
    STOP_UNCONFIRMED = "stop_unconfirmed"
    STOP_CONFIRMED = "stop_confirmed"


class Actor(Protocol):
    """Transport for one actor owned by this Ray driver."""

    def ready(self) -> bool:
        """Check startup and actor reachability."""
        ...

    def identify(self, nonce: str) -> RayActorIdentity | None:
        """Verify the creation nonce and return the concrete Ray identity."""
        ...

    def load(self, model: str) -> None:
        """Wait for model loading or report an uncertain outcome."""
        ...

    def execute(
        self, entrypoint: str, payload: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        """Wait for scientific execution or report an uncertain outcome."""
        ...

    def begin(self, entrypoint: str, payload: dict[str, JsonValue]) -> None:
        """Submit an execution without waiting for the result."""
        ...

    def poll(self) -> dict[str, JsonValue] | None:
        """Return the execution result once it is ready."""
        ...

    def terminate(self) -> TerminationEvidence:
        """Distinguish drain uncertainty from a possibly submitted stop."""
        ...


class ActorFactory(Protocol):
    """Provision one actor with Vision-selected placement requirements."""

    def start(
        self,
        resources: Resources,
        factory: WorkerFactory,
        locator: ActorLocator | None,
        /,
    ) -> Actor:
        """Submit a normal actor or a journaled recoverable actor."""
        ...

    def recover(self, locator: ActorLocator) -> Actor | None:
        """Locate an actor by name without creating or replacing it."""
        ...


class _State(Enum):
    STARTING = "starting"
    READY = "ready"
    EXECUTING = "executing"
    QUARANTINED = "quarantined"
    TERMINATING = "terminating"


@dataclass(slots=True)
class _Slot:
    actor: Actor | None = None
    state: _State = _State.STARTING
    locator: ActorLocator | None = None
    identity: RayActorIdentity | None = None


class RayBridge:
    """Track actor handles per driver without scheduling or business routing.

    Every allocated slot has one Vision owner. Uncertain startup or execution
    keeps the slot reserved and prevents further scientific work. Destruction
    is retriable and cannot release an unconfirmed slot.
    """

    def __init__(
        self,
        actor_factory: ActorFactory,
        factories: Mapping[str, WorkerFactory],
        *,
        max_workers: int,
    ) -> None:
        """Snapshot trusted worker profile bindings and driver capacity."""
        if max_workers < 1:
            raise ValueError("Ray worker capacity must be positive")

        self._actor_factory = actor_factory
        self._factories = dict(factories)
        self._max_workers = max_workers
        self._slots: dict[str, _Slot] = {}
        self._confirmed_stops: dict[
            str, tuple[ActorLocator | None, RayActorIdentity | None]
        ] = {}

    def dispatch(self, operation: Operation) -> Outcome:
        """Apply one validated operation in the caller's supplied order."""
        if isinstance(operation, (Start, StartRecoverable)):
            return self._start(operation)
        if isinstance(operation, Inspect):
            locator = ActorLocator(operation.worker, operation.nonce)
            identified = self._find(locator)
            if identified is None:
                return Error(code="unavailable")
            return IdentityResult(identity=identified[1])
        if isinstance(operation, Reconcile):
            return self._reconcile(operation)

        slot = self._slots.get(operation.worker)
        if isinstance(operation, (Load, Execute)):
            return self._run(operation, slot)
        if isinstance(operation, BeginExecution):
            return self._begin(operation, slot)
        if isinstance(operation, PollExecution):
            return self._poll(slot)
        if isinstance(operation, Destroy):
            return self._destroy(operation.worker, slot)

        if operation.worker in self._confirmed_stops:
            return StatusResult(state="absent")
        return self._status(slot)

    def _start(self, start: Start | StartRecoverable) -> Outcome:
        if start.worker in self._slots or start.worker in self._confirmed_stops:
            return Error(code="worker_exists")
        factory = self._factories.get(start.profile)
        if factory is None:
            return Error(code="unknown_profile")
        gpu_quantity, fractional_gpu = divmod(
            start.resources.gpu_millis, _GPU_MILLIUNITS
        )
        if (
            fractional_gpu
            or gpu_quantity > _MAX_RAY_GPU_QUANTITY
            or start.resources.vram_bytes
        ):
            return Error(code="invalid_request")
        if len(self._slots) >= self._max_workers:
            return Error(code="worker_busy")

        locator = (
            ActorLocator(start.worker, start.nonce)
            if isinstance(start, StartRecoverable)
            else None
        )
        slot = _Slot(locator=locator)
        self._slots[start.worker] = slot
        try:
            slot.actor = self._actor_factory.start(
                start.resources, factory, locator
            )
            if slot.actor.ready():
                if locator is None:
                    slot.state = _State.READY
                    return Ack()
                identity = slot.actor.identify(locator.nonce)
                if identity is not None:
                    slot.identity = identity
                    slot.state = _State.READY
                    return IdentityResult(identity=identity)
        except BackendUnavailable:
            pass

        return Error(code="unavailable")

    def _find(
        self, locator: ActorLocator
    ) -> tuple[Actor, RayActorIdentity] | None:
        if locator.worker in self._confirmed_stops:
            return None

        slot = self._slots.get(locator.worker)
        if slot is not None and slot.locator != locator:
            return None

        try:
            actor = slot.actor if slot is not None else None
            if actor is None:
                actor = self._actor_factory.recover(locator)
            identity = None if actor is None else actor.identify(locator.nonce)
        except (BackendUnavailable, WorkerFailure):
            return None

        if actor is None or identity is None:
            return None
        if slot is not None and slot.identity not in (None, identity):
            return None
        return actor, identity

    def _reconcile(self, operation: Reconcile) -> Outcome:
        locator = ActorLocator(operation.worker, operation.nonce)
        confirmed = self._confirmed_stops.get(operation.worker)
        if confirmed is not None:
            if confirmed == (locator, operation.identity):
                return Ack()
            return Error(code="termination_unconfirmed")

        slot = self._slots.get(operation.worker)
        if slot is not None and slot.locator != locator:
            return Error(code="termination_unconfirmed")
        if (
            slot is not None
            and slot.actor is not None
            and slot.identity is not None
        ):
            if slot.identity != operation.identity:
                return Error(code="termination_unconfirmed")
            return self._destroy(operation.worker, slot)

        found = self._find(locator)
        if found is None:
            return Error(code="termination_unconfirmed")
        actor, identity = found
        if identity != operation.identity or (
            slot is None and len(self._slots) >= self._max_workers
        ):
            return Error(code="termination_unconfirmed")

        retiring = _Slot(actor, _State.TERMINATING, locator, identity)
        return self._destroy(operation.worker, retiring)

    @staticmethod
    def _run(operation: Load | Execute, slot: _Slot | None) -> Outcome:
        if slot is None:
            return Error(code="unknown_worker")
        if slot.actor is None or slot.state is not _State.READY:
            return Error(code="invalid_state")

        try:
            if isinstance(operation, Load):
                slot.actor.load(operation.model)
                return Ack()
            return Result(
                output=slot.actor.execute(operation.entrypoint, operation.input)
            )
        except (WorkerFailure, ValidationError):
            return Error(code="worker_failure")
        except BackendUnavailable:
            slot.state = _State.QUARANTINED
            return Error(code="unavailable")

    @staticmethod
    def _begin(operation: BeginExecution, slot: _Slot | None) -> Outcome:
        if slot is None:
            return Error(code="unknown_worker")
        if slot.actor is None or slot.state is not _State.READY:
            return Error(code="invalid_state")

        try:
            slot.actor.begin(operation.entrypoint, operation.input)
        except BackendUnavailable:
            slot.state = _State.QUARANTINED
            return Error(code="unavailable")

        slot.state = _State.EXECUTING
        return Ack()

    @staticmethod
    def _poll(slot: _Slot | None) -> Outcome:
        if slot is None:
            return Error(code="unknown_worker")
        if slot.actor is None or slot.state is not _State.EXECUTING:
            return Error(code="invalid_state")

        try:
            output = slot.actor.poll()
            if output is None:
                return Pending()
            result = Result(output=output)
        except (WorkerFailure, ValidationError):
            slot.state = _State.READY
            return Error(code="worker_failure")
        except BackendUnavailable:
            slot.state = _State.QUARANTINED
            return Error(code="unavailable")

        slot.state = _State.READY
        return result

    def _destroy(self, worker: str, slot: _Slot | None) -> Outcome:
        if worker in self._confirmed_stops:
            return Ack()
        if slot is None:
            return Error(code="unknown_worker")

        slot.state = _State.TERMINATING
        if slot.actor is None:
            return Error(code="termination_unconfirmed")

        evidence = slot.actor.terminate()
        if evidence is not TerminationEvidence.STOP_CONFIRMED:
            # Recovered actors retain accepted drain and stop references.
            # An unreachable orphan without either reference must leave
            # room for independent retirements through the same bridge.
            if (
                evidence is not TerminationEvidence.DRAIN_UNCONFIRMED
                or worker in self._slots
            ):
                self._slots[worker] = slot
            return Error(code="termination_unconfirmed")

        self._slots.pop(worker, None)
        self._confirmed_stops[worker] = (slot.locator, slot.identity)
        if len(self._confirmed_stops) > self._max_workers:
            del self._confirmed_stops[next(iter(self._confirmed_stops))]
        return Ack()

    @staticmethod
    def _status(slot: _Slot | None) -> StatusResult:
        if (
            slot is None
            or slot.actor is None
            or slot.state not in (_State.STARTING, _State.READY)
        ):
            return StatusResult(state="unknown")

        try:
            if slot.actor.ready():
                slot.state = _State.READY
                return StatusResult(state="ready")
        except BackendUnavailable:
            pass

        if slot.state is _State.READY:
            slot.state = _State.QUARANTINED
        return StatusResult(state="unknown")


class _ScientificActor:
    """Serializes operations and drains trusted scientific work before exiting."""

    def __init__(self, factory: WorkerFactory, nonce: str | None) -> None:
        try:
            self._worker = factory()
        except Exception:
            raise WorkerFailure("Worker initialization failed") from None

        context = get_runtime_context()
        actor_id = context.get_actor_id()
        if actor_id is None:
            raise WorkerFailure("Missing Ray actor identity")

        self._identity = RayActorIdentity(
            session=context.get_session_name(),
            job=context.get_job_id(),
            actor=actor_id,
        )
        self._nonce = nonce
        self._accepting_work = True
        self._drained = False

    def ready(self) -> RayActorIdentity | None:
        """Return the actor identity while the worker accepts work."""
        return self._identity if self._accepting_work else None

    def identify(self, nonce: str) -> RayActorIdentity | None:
        """Return identity only for the original journaled nonce."""
        return self._identity if self._nonce == nonce else None

    def load(self, model: str) -> None:
        """Apply Vision's model load request."""
        if not self._accepting_work:
            raise WorkerFailure("Worker is draining")

        try:
            self._worker.load(model)
        except Exception:
            raise WorkerFailure("Model load failed") from None

    def execute(
        self, entrypoint: str, payload: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        """Run the scientific operation without retaining its request."""
        if not self._accepting_work:
            raise WorkerFailure("Worker is draining")

        try:
            return self._worker.execute(entrypoint, payload)
        except Exception:
            raise WorkerFailure("Worker execution failed") from None

    def drain(self) -> RayActorIdentity:
        """Stop admission and join worker-owned native resources."""
        self._accepting_work = False
        if not self._drained:
            try:
                self._worker.drain()
            except Exception:
                raise WorkerFailure("Worker drain failed") from None

            self._drained = True

        return self._identity

    def stop(self) -> None:
        """Exit through Ray's public actor termination API after draining."""
        if not self._drained:
            raise WorkerFailure("Worker has not drained")

        exit_actor()


@runtime_checkable
class _RayMethod(Protocol):
    """Ray materializes remote methods dynamically on native and client handles."""

    def remote(self, *args: object) -> object:
        """Submit a method and return an SDK-owned reference."""
        ...


_attribute: Callable[[object, str], object] = getattr


@runtime_checkable
class _RayRuntime(Protocol):
    """Public Ray functions shared by native and Ray Client deployments."""

    def init(
        self,
        *,
        address: str | None,
        namespace: str,
        log_to_driver: bool,
        include_dashboard: bool | None = None,
    ) -> object: ...

    def get(self, ref: object, /, *, timeout: float) -> object: ...

    def wait(
        self, refs: list[object], /, *, timeout: float
    ) -> tuple[list[object], list[object]]: ...

    def get_actor(self, name: str, *, namespace: str) -> object: ...

    def shutdown(self) -> None: ...


def _runtime() -> _RayRuntime:
    sdk: object = ray
    if not isinstance(sdk, _RayRuntime):
        raise BackendUnavailable("Missing public Ray Core API")
    return sdk


class RayActor:
    """Run bounded waits against public Ray references.

    Native and Ray Client references have different runtime classes. Only the
    SDK produces references here, and all results are validated before use.
    A timed-out Ray call may still execute. Termination never calls
    ``ray.cancel()`` and requires an explicit drain response before actor exit.
    """

    def __init__(
        self, handle: object, runtime: _RayRuntime, timeout_seconds: float
    ) -> None:
        """Bind one SDK-owned native or Ray Client actor handle."""
        self._runtime = runtime
        self._handle = handle
        self._timeout_seconds = timeout_seconds
        self._drained = False
        self._identity: RayActorIdentity | None = None
        self._drain_ref: object | None = None
        self._exit_ref: object | None = None
        self._execution_ref: object | None = None

    def _submit(
        self, name: str, *args: object, deadline: float | None = None
    ) -> object:
        method = _attribute(self._handle, name)
        if not isinstance(method, _RayMethod):
            raise BackendUnavailable("Missing Ray actor method")

        if deadline is None:
            deadline = monotonic() + self._timeout_seconds

        # Ray can publish the preceding ObjectRef before decrementing the
        # handle's pending-call count. This exception is raised before a new
        # task is created. Errors while resolving an accepted ref never retry.
        for delay in _PENDING_SUBMISSION_BACKOFF:
            try:
                return method.remote(*args)
            except PendingCallsLimitExceeded:
                if monotonic() + delay >= deadline:
                    raise
                sleep(delay)
                if monotonic() >= deadline:
                    raise
        return method.remote(*args)

    def _resolve(self, ref: object, *, deadline: float) -> object:
        return self._runtime.get(ref, timeout=max(0.0, deadline - monotonic()))

    def _call(self, name: str, *args: object) -> object:
        deadline = monotonic() + self._timeout_seconds
        try:
            reference = self._submit(name, *args, deadline=deadline)
            return self._resolve(reference, deadline=deadline)
        except RayTaskError:
            raise WorkerFailure("Worker operation failed") from None
        except Exception:
            raise BackendUnavailable(
                "Ray operation outcome is unknown"
            ) from None

    def ready(self) -> bool:
        """Probe readiness while preserving uncertainty on transport failures."""
        try:
            identity = self._call("ready")
            return self._record_identity(identity)
        except WorkerFailure:
            return False

    def identify(self, nonce: str) -> RayActorIdentity | None:
        """Read the actor identity even when it is already draining."""
        identity = self._call("identify", nonce)
        return self._identity if self._record_identity(identity) else None

    def _record_identity(self, identity: object) -> bool:
        if not isinstance(identity, RayActorIdentity):
            return False
        if self._identity is not None and self._identity != identity:
            return False
        self._identity = identity
        return True

    def load(self, model: str) -> None:
        """Wait for model loading to complete."""
        self._call("load", model)

    def execute(
        self, entrypoint: str, payload: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        """Wait for and validate the remote scientific output object."""
        deadline = monotonic() + self._timeout_seconds
        self.begin(entrypoint, payload)
        output = self._collect(deadline)
        if output is None:
            # Synchronous callers cannot poll. Quarantine while keeping the
            # accepted reference for reconciliation before drain.
            raise BackendUnavailable("Ray execution wait expired")
        return output

    def begin(self, entrypoint: str, payload: dict[str, JsonValue]) -> None:
        """Retain the public Ray ObjectRef for this generation's only call."""
        if self._execution_ref is not None:
            raise BackendUnavailable("An actor execution is already in flight")

        try:
            self._execution_ref = self._submit("execute", entrypoint, payload)
        except Exception:
            raise BackendUnavailable(
                "Ray submission outcome is unknown"
            ) from None

    def poll(self) -> dict[str, JsonValue] | None:
        """Collect scientific output only after Ray reports the reference ready."""
        return self._collect(None)

    def _collect(self, deadline: float | None) -> dict[str, JsonValue] | None:
        reference = self._execution_ref
        if reference is None:
            raise BackendUnavailable("Missing actor execution reference")

        try:
            if deadline is None:
                ready, _waiting = self._runtime.wait([reference], timeout=0)
                if not ready:
                    return None
                deadline = monotonic()
            output = self._resolve(reference, deadline=deadline)
        except RayTaskError:
            self._execution_ref = None
            raise WorkerFailure("Worker operation failed") from None
        except GetTimeoutError:
            # The SDK wait elapsed. Only Rust owns the computation deadline.
            return None
        except Exception:
            raise BackendUnavailable(
                "Ray execution outcome is unknown"
            ) from None

        self._execution_ref = None
        return Result.model_validate({"output": output}).output

    def terminate(self) -> TerminationEvidence:
        """Drain first, then wait for the public stop call's actor-death signal."""
        if self._execution_ref is not None:
            try:
                if self.poll() is None:
                    return TerminationEvidence.DRAIN_UNCONFIRMED
            except (WorkerFailure, ValidationError):
                # The call settled. Retirement cannot publish its output.
                pass
            except BackendUnavailable:
                return TerminationEvidence.DRAIN_UNCONFIRMED

        if not self._drained:
            self._drained = self._confirm_drain()
            if not self._drained:
                if self._drain_ref is not None:
                    return TerminationEvidence.DRAIN_ACCEPTED
                return TerminationEvidence.DRAIN_UNCONFIRMED

        if self._confirm_exit():
            return TerminationEvidence.STOP_CONFIRMED
        return TerminationEvidence.STOP_UNCONFIRMED

    def _confirm_drain(self) -> bool:
        deadline = monotonic() + self._timeout_seconds
        try:
            if self._drain_ref is None:
                self._drain_ref = self._submit("drain", deadline=deadline)
            identity = self._resolve(self._drain_ref, deadline=deadline)
        except RayTaskError:
            # A completed failed drain may be retried by reconciliation.
            self._drain_ref = None
            return False
        except Exception:
            return False
        return self._record_identity(identity)

    def _confirm_exit(self) -> bool:
        deadline = monotonic() + self._timeout_seconds
        try:
            if self._exit_ref is None:
                self._exit_ref = self._submit("stop", deadline=deadline)
            self._resolve(self._exit_ref, deadline=deadline)
        except ActorDiedError as error:
            # Ray 2.59 reports this detail for the public exit_actor call.
            # Other death reports may reflect node loss rather than process exit.
            return (
                self._exit_ref is not None
                and self._identity is not None
                and error.actor_id == self._identity.actor
                and "INTENDED_USER_EXIT" in error.error_msg
                and "exit_actor() is called." in error.error_msg
            )
        except Exception:
            return False

        return False


class _RayActorFactory:
    """Apply Ray's logical placement options without retries or restarts."""

    def __init__(
        self, runtime: _RayRuntime, timeout_seconds: float, namespace: str
    ) -> None:
        self._runtime = runtime
        self._namespace = namespace
        self._actor_class = ray.remote(_ScientificActor)
        self._timeout_seconds = timeout_seconds

    def start(
        self,
        resources: Resources,
        factory: WorkerFactory,
        locator: ActorLocator | None,
        /,
    ) -> Actor:
        """Create a serialized actor, detached only for a journaled generation."""
        try:
            handle: object = self._actor_class.options(
                num_cpus=resources.cpu_millis / 1000,
                num_gpus=resources.gpu_millis // _GPU_MILLIUNITS,
                memory=resources.memory_bytes,
                max_restarts=0,
                max_task_retries=0,
                max_concurrency=1,
                max_pending_calls=1,
                name=None if locator is None else locator.name(),
                lifetime=None if locator is None else "detached",
            ).remote(factory, None if locator is None else locator.nonce)
        except Exception:
            raise BackendUnavailable(
                "Ray worker startup outcome is unknown"
            ) from None

        return RayActor(handle, self._runtime, self._timeout_seconds)

    def recover(self, locator: ActorLocator) -> Actor | None:
        """Look up a named actor without treating lookup failure as cessation."""
        try:
            handle = self._runtime.get_actor(
                locator.name(), namespace=self._namespace
            )
        except Exception:
            return None

        return RayActor(handle, self._runtime, self._timeout_seconds)


@dataclass(frozen=True, slots=True)
class RaySettings:
    """Trusted start-up settings for one Ray execution driver.

    Managed mode starts its own local cluster. Distributed mode connects
    only to an explicit operator-provided cluster address. Cluster credentials
    and TLS belong to the launcher environment and Ray deployment.
    """

    mode: Literal["managed", "distributed"]
    address: str | None = None
    namespace: str = "galadril-vision"
    call_timeout_seconds: float = 30.0
    max_workers: int = 64

    def __post_init__(self) -> None:
        """Validate settings before starting or connecting to any Ray process."""
        if self.mode == "managed":
            if self.address is not None:
                raise ValueError("Managed Ray starts its own local cluster")
        elif self.mode == "distributed":
            _validate_address(self.address)
        else:
            raise ValueError("Unknown Ray execution mode")

        if not self.namespace.strip() or self.max_workers < 1:
            raise ValueError("Invalid Ray namespace or worker capacity")
        if (
            not math.isfinite(self.call_timeout_seconds)
            or self.call_timeout_seconds <= 0
        ):
            raise ValueError("Ray call timeout must be finite and positive")


def _validate_address(address: str | None) -> None:
    if not address or any(
        ch.isspace() or not ch.isprintable() for ch in address
    ):
        raise ValueError("Distributed Ray requires an explicit cluster address")

    target = urlsplit(address if "://" in address else f"//{address}")
    if (
        target.scheme not in ("", "ray")
        or not target.hostname
        or target.port is None
        or target.username is not None
        or target.path
        or target.query
        or target.fragment
    ):
        raise ValueError(
            "Ray cluster address must be host:port or ray://host:port"
        )


def run_ray_bridge(
    settings: RaySettings,
    factories: Mapping[str, WorkerFactory],
    *,
    max_frame_bytes: int = DEFAULT_FRAME_BYTES,
    models: AbstractContextManager[None] | None = None,
) -> None:
    """Serve the private Vision stdio link in a dedicated Python process.

    Recoverable actors are detached and independently identified from the
    persisted locator. A bridge restart loses its in-memory proof of actor
    termination. Rust retains any reservation without authoritative evidence.
    """
    runtime = _runtime()
    with protocol_stdout() as sink:
        try:
            if settings.mode == "managed":
                runtime.init(
                    address="local",
                    namespace=settings.namespace,
                    include_dashboard=False,
                    log_to_driver=False,
                )
            else:
                runtime.init(
                    address=settings.address,
                    namespace=settings.namespace,
                    log_to_driver=False,
                )

            bridge = RayBridge(
                _RayActorFactory(
                    runtime, settings.call_timeout_seconds, settings.namespace
                ),
                factories,
                max_workers=settings.max_workers,
            )
            with models or nullcontext():
                serve(
                    sys.stdin.buffer,
                    sink,
                    bridge.dispatch,
                    max_frame_bytes=max_frame_bytes,
                )
        finally:
            runtime.shutdown()
