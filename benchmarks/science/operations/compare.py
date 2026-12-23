"""Consume a Local log on stdin and a managed Ray log on file descriptor 3."""

import os
import sys

from science.operations.pair import compare


def main() -> int:
    """Print only the allowlisted aggregates, including on malformed input."""
    try:
        with os.fdopen(3, encoding="utf-8") as ray:
            report = compare(sys.stdin, ray)
    except (OSError, ValueError):
        print(
            "Incomplete, invalid or mismatched schedule evidence",
            file=sys.stderr,
        )
        return 2
    print(report.model_dump_json(indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
