"""Run an explicitly authorized dual-driver challenge."""

import argparse
import asyncio
import sys
from pathlib import Path

from pydantic import TypeAdapter

from science.isolation import Trial, qualify
from science.isolation.driver import LocalDriver


class _Options(argparse.Namespace):
    left: str
    right: str
    batches: int
    stagger: float
    timeout: float


def main() -> None:
    """Emit a private JSON report only after the complete paired challenge."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--left", required=True)
    parser.add_argument("--right", required=True)
    parser.add_argument("--batches", default=4, type=int)
    parser.add_argument("--stagger", default=0.1, type=float)
    parser.add_argument("--timeout", default=60.0, type=float)
    options = _Options()
    parser.parse_args(namespace=options)
    trials = asyncio.run(
        qualify(
            LocalDriver(Path("left.sock"), options.left),
            LocalDriver(Path("right.sock"), options.right),
            batches=options.batches,
            stagger_seconds=options.stagger,
            timeout_seconds=options.timeout,
        )
    )
    sys.stdout.buffer.write(
        TypeAdapter(tuple[Trial, ...]).dump_json(trials) + b"\n"
    )


if __name__ == "__main__":
    main()
