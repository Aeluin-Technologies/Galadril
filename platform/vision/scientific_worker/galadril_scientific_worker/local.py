"""One worker reservation per process-owned Local transport session."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from enum import Enum, auto

from galadril_execution_adapter.wire import (
    Ack,
    Destroy,
    Error,
    Execute,
    Load,
    Operation,
    Outcome,
    Result,
    Start,
    Status,
    StatusResult,
)
from galadril_execution_adapter.worker import Worker, WorkerFactory

logger = logging.getLogger(__name__)


class _Phase(Enum):
    FRESH = auto()
    STARTING = auto()
    READY = auto()
    DRAINING = auto()
    RETIRED = auto()


class LocalWorkerSession:
    """Track a single worker generation until the supervising process reaps it."""

    def __init__(self, factories: Mapping[str, WorkerFactory]) -> None:
        self._factories = dict(factories)
        self._worker_id: str | None = None
        self._worker: Worker | None = None
        self._phase = _Phase.FRESH

    def dispatch(self, operation: Operation) -> Outcome:
        """Execute one operation at a time under the pipe owner's reservation."""
        if isinstance(operation, Start):
            return self._start(operation)
        if isinstance(operation, Status):
            return self._status(operation.worker)
        if operation.worker != self._worker_id:
            return Error(code="unknown_worker")
        if isinstance(operation, Destroy):
            return self._destroy()
        if not isinstance(operation, (Load, Execute)):
            return Error(code="invalid_request")
        if self._phase is not _Phase.READY or self._worker is None:
            return Error(code="invalid_state")

        try:
            if isinstance(operation, Load):
                self._worker.load(operation.model)
                return Ack()
            return Result(
                output=self._worker.execute(
                    operation.entrypoint, operation.input
                )
            )
        except ValueError:
            return Error(code="invalid_request")
        except Exception as error:
            logger.warning(
                "Scientific execution failed (%s)", type(error).__name__
            )
            return Error(code="worker_failure")

    def drain(self) -> None:
        """Retire the session and await the worker's own native cleanup."""
        if self._phase is _Phase.RETIRED:
            return
        self._phase = _Phase.DRAINING
        if self._worker is not None:
            self._worker.drain()
            self._worker = None
        self._phase = _Phase.RETIRED

    def _start(self, request: Start) -> Outcome:
        if self._phase is not _Phase.FRESH:
            return Error(code="invalid_state")
        factory = self._factories.get(request.profile)
        if factory is None:
            return Error(code="unknown_profile")
        if request.resources.gpu_millis or request.resources.vram_bytes:
            return Error(code="unavailable")

        self._worker_id = request.worker
        self._phase = _Phase.STARTING
        try:
            self._worker = factory()
        except Exception as error:
            logger.warning(
                "Scientific startup failed (%s)", type(error).__name__
            )
            return Error(code="worker_failure")
        self._phase = _Phase.READY
        return Ack()

    def _status(self, worker_id: str) -> Outcome:
        if worker_id == self._worker_id:
            if self._phase is _Phase.RETIRED:
                return StatusResult(state="absent")
            if self._phase is _Phase.READY:
                return StatusResult(state="ready")
        return StatusResult(state="unknown")

    def _destroy(self) -> Outcome:
        if self._phase is _Phase.STARTING:
            return Error(code="termination_unconfirmed")
        try:
            self.drain()
        except Exception as error:
            logger.warning("Scientific drain failed (%s)", type(error).__name__)
            return Error(code="termination_unconfirmed")
        return Ack()
