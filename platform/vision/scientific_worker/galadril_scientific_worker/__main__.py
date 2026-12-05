"""CLI entry point supporting the local and Ray execution adapters."""

from __future__ import annotations

import logging
from collections.abc import Sequence

from galadril_scientific_worker.launcher import (
    parse_arguments,
    provisioned_factories,
    run_local,
)

logger = logging.getLogger(__name__)


def main(arguments: Sequence[str] | None = None) -> int:
    """Start the operator-selected worker adapter."""
    options = parse_arguments(
        arguments, modes=("local", "managed", "distributed")
    )
    try:
        if options.mode == "local" and options.address is not None:
            raise ValueError("Local mode does not accept a Ray address")
        factories = provisioned_factories(options)
        if options.mode == "local":
            run_local(factories)
        else:
            from galadril_execution_adapter.ray_backend import (
                RaySettings,
                run_ray_bridge,
            )

            run_ray_bridge(
                RaySettings(
                    mode=options.mode,
                    address=options.address,
                    namespace=options.namespace,
                    call_timeout_seconds=options.call_timeout_seconds,
                    max_workers=options.max_workers,
                ),
                factories,
            )
    except Exception as error:
        logger.error("Scientific adapter exited (%s)", type(error).__name__)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
