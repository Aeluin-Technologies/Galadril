"""CLI entry point supporting the local and Ray execution adapters."""

from __future__ import annotations

import logging
import os
from collections.abc import Sequence

from galadril_scientific_worker.launcher import (
    parse_arguments,
    provisioned_factories,
    run_local,
)

logger = logging.getLogger(__name__)


def main(arguments: Sequence[str] | None = None) -> int:
    """Start the operator-selected worker adapter."""
    return run_worker(arguments, frozenset())


def run_worker(
    arguments: Sequence[str] | None, bindings: frozenset[str]
) -> int:
    """Compose the worker with native bindings fixed by the binary entrypoint."""
    options = parse_arguments(
        arguments, modes=("local", "managed", "distributed")
    )
    try:
        if options.mode == "local" and options.address is not None:
            raise ValueError("Local mode does not accept a Ray address")
        factories = provisioned_factories(options, bindings=bindings)
        if options.mode == "local":
            run_local(factories)
        else:
            from galadril_execution_adapter.ray_backend import (
                RaySettings,
                run_ray_bridge,
            )

            settings = RaySettings(
                mode=options.mode,
                address=options.address,
                namespace=options.namespace,
                call_timeout_seconds=options.call_timeout_seconds,
                max_workers=options.max_workers,
            )
            if os.getenv("GALADRIL_MODEL_RAY_BIND"):
                from galadril_scientific_worker.model_listener import (
                    serve_models,
                )

                run_ray_bridge(
                    settings,
                    factories,
                    models=serve_models(
                        settings.max_workers, settings.call_timeout_seconds
                    ),
                )
            else:
                run_ray_bridge(settings, factories)
    except Exception as error:
        logger.error("Scientific adapter exited (%s)", type(error).__name__)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
