"""Closed test-only protocol for one assignment chosen by the Rust reader."""

import json
import sys
from contextlib import redirect_stdout
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from amarth.trials.population_effect import Assignment


def main() -> int:
    """Accept exactly one bounded record and publish only a validated result."""
    if len(sys.argv) != 1:
        return 2
    assignment: Assignment
    # One extra byte detects any suffix, including a second assignment.
    match sys.stdin.buffer.read(len(b"separate\n") + 1):
        case b"linked\n":
            assignment = "linked"
        case b"separate\n":
            assignment = "separate"
        case _:
            return 2

    try:
        # Keep import-time and estimator diagnostics off the response channel.
        with redirect_stdout(sys.stderr):
            from amarth.trials.population_effect import estimate

            ate = estimate(assignment)
        response = json.dumps(
            {"assignment": assignment, "ate": ate},
            allow_nan=False,
            separators=(",", ":"),
        )
    except Exception:
        return 1
    sys.stdout.buffer.write(response.encode("ascii") + b"\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
