"""Print a private, versioned operational report for one trial."""

import argparse
import hashlib
import json
import os
import time

from science.operations.grafana import collect
from science.operations.signals import Engine, Window, queries


class _Options(argparse.Namespace):
    start: int
    end: int
    engine: str


def main() -> int:
    """Return a nonzero status for incomplete evidence even on HTTP success."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("start", type=int)
    parser.add_argument("end", type=int)
    parser.add_argument("engine", choices=tuple(Engine))
    args = parser.parse_args(namespace=_Options())
    window = Window(args.start, args.end, args.engine)
    if window.end > time.time():
        parser.error("Choose a completed UTC window")
    report = collect(window, os.environ.get("GRAFANA_VIEWER_TOKEN", ""))
    digest = hashlib.sha256(
        json.dumps(queries(window), sort_keys=True).encode()
    )
    print(
        json.dumps(
            {
                "version": 1,
                "scope": "environment",
                "start": window.start,
                "end": window.end,
                "engine": window.engine,
                "queries_sha256": digest.hexdigest(),
                "complete": report.complete,
                "values": report.values,
                "gaps": report.gaps,
            },
            sort_keys=True,
            allow_nan=False,
        )
    )
    return 0 if report.complete else 2


if __name__ == "__main__":
    raise SystemExit(main())
