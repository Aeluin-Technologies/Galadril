"""CLI entry point with no dependency on the Ray execution adapter."""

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
    """Start a worker process using only the Local execution adapter."""
    return run_worker(arguments, frozenset())


def run_worker(
    arguments: Sequence[str] | None, bindings: frozenset[str]
) -> int:
    """Compose the worker with native bindings fixed by the binary entrypoint."""
    options = parse_arguments(arguments, modes=("local",))
    try:
        run_local(provisioned_factories(options, bindings=bindings))
    except Exception as error:
        logger.error("Scientific adapter exited (%s)", type(error).__name__)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
