"""Host-owned worker interface for trusted scientific profiles."""

from collections.abc import Callable
from typing import Protocol

from pydantic import JsonValue


class Worker(Protocol):
    """Owns the scientific resources of exactly one provisioned worker.

    A profile's factory binds its permitted models and entrypoints out of
    band. A worker completes each operation synchronously, including native
    calls that outlive a logical cancellation. A drain can be retried after
    failure and cannot acknowledge while native work or owned subprocesses
    are active.
    """

    def load(self, model: str) -> None:
        """Load a trusted model into this worker."""
        ...

    def execute(
        self, entrypoint: str, payload: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        """Run an admitted scientific invocation and return its result."""
        ...

    def drain(self) -> None:
        """Join remaining work and release external resources before exit."""
        ...


type WorkerFactory = Callable[[], Worker]
