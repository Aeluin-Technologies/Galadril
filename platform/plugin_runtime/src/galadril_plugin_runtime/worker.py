"""Independent service lifecycle; discovery never starts external-account work."""

from __future__ import annotations

import argparse
import asyncio
import math
import os
import signal
from collections.abc import Mapping
from inspect import iscoroutinefunction
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict
from structlog.stdlib import get_logger

from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_runtime.registry import PluginServiceUnavailableError

logger = get_logger(__name__)


class _RunnerOptions(BaseModel):
    """CLI choice of one explicitly deployed service."""

    model_config = ConfigDict(strict=True)

    plugin: str
    service: str


@runtime_checkable
class PluginService(Protocol):
    """Cooperative service owned by the independent worker process."""

    async def run(self, stop: asyncio.Event) -> None: ...


def _observe_worker_result(task: asyncio.Future[None]) -> None:
    """Consume a late task error while the worker process is shutting down."""
    if not task.cancelled():
        task.exception()


async def run_service(
    worker: PluginService, stop: asyncio.Event, *, grace_seconds: float = 20
) -> None:
    """Wait for cooperative shutdown and signal cancellation at its deadline.

    A task can decline cancellation. The dedicated process remains under the
    deployment's termination grace period while the event loop drains it.

    Raises:
        ValueError: The shutdown grace period is non-positive or non-finite.
        RuntimeError: The worker is still running at the shutdown deadline.
    """
    if not math.isfinite(grace_seconds) or grace_seconds <= 0:
        raise ValueError("Shutdown grace period must be positive and finite")

    running = asyncio.create_task(worker.run(stop))
    stopping = asyncio.create_task(stop.wait())
    try:
        done, _ = await asyncio.wait(
            (running, stopping), return_when=asyncio.FIRST_COMPLETED
        )
        if running not in done:
            done, _ = await asyncio.wait((running,), timeout=grace_seconds)
            if running not in done:
                raise RuntimeError("Plugin service shutdown deadline exceeded")
        await running
    finally:
        stopping.cancel()
        if not running.done():
            running.cancel()
        running.add_done_callback(_observe_worker_result)
        await asyncio.gather(stopping, return_exceptions=True)


async def serve(
    plugin: str, service: str, environment: Mapping[str, str]
) -> None:
    """Run one available Python service with process-owned signal handling.

    Raises:
        PluginServiceUnavailableError: The service is unavailable for Python execution.
        RuntimeError: Admission, construction or service execution failed.
            The reported error omits private plugin configuration.
    """
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    registered: list[signal.Signals] = []
    admitted = False
    started = False
    try:
        factory = PluginRegistry.discover().service(plugin, service)
        admitted = True
        worker = factory(environment)
        if not isinstance(worker, PluginService) or not iscoroutinefunction(
            worker.run
        ):
            raise TypeError("Plugin factory must return an async service")

        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)
            registered.append(sig)
        logger.info(
            "plugin.service.started", plugin_id=plugin, service_id=service
        )
        started = True
        await run_service(worker, stop)
    except Exception as error:
        if not admitted and isinstance(error, PluginServiceUnavailableError):
            raise
        if started:
            logger.error(
                "plugin.service.failed",
                plugin_id=plugin,
                service_id=service,
                error_type=type(error).__name__,
            )
            raise RuntimeError("Plugin service execution failed") from None
        logger.error(
            "plugin.service.startup_failed",
            error_type=type(error).__name__,
        )
        raise RuntimeError("Plugin service startup failed") from None
    finally:
        for sig in registered:
            loop.remove_signal_handler(sig)
        if started:
            logger.info(
                "plugin.service.stopped", plugin_id=plugin, service_id=service
            )


def main() -> None:
    from galadril_plugin_runtime.telemetry import telemetry

    parser = argparse.ArgumentParser(
        description="Run one explicitly deployed official plugin microservice."
    )
    parser.add_argument("plugin")
    parser.add_argument("service")
    args = _RunnerOptions.model_validate(vars(parser.parse_args()))
    with telemetry(f"galadril-plugin-{args.plugin}-{args.service}"):
        asyncio.run(serve(args.plugin, args.service, os.environ))


if __name__ == "__main__":
    main()
