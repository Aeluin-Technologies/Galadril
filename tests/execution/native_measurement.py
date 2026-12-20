"""Measure checked Linux worker invocations in each owning Firecracker test."""

import json
import os
import resource
import statistics
import time
from collections.abc import Callable


def measure(profile: str, run: Callable[[], None]) -> None:
    """Collect wall time and child CPU after warm-up, retaining result assertions."""
    run()
    if os.getenv("GALADRIL_EXECUTION_BENCH") != "1":
        return
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    samples: list[float] = []
    for _ in range(25):
        start = time.monotonic_ns()
        run()
        samples.append((time.monotonic_ns() - start) / 1e6)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime
    print(
        "NATIVE_MEASUREMENT",
        json.dumps(
            {
                "profile": profile,
                "samples": len(samples),
                "p50_ms": statistics.median(samples),
                "p95_ms": sorted(samples)[23],
                "max_ms": max(samples),
                "mean_cpu_ms": cpu * 1000 / len(samples),
                "children_max_rss_kib": after.ru_maxrss,
                "runs_per_second": len(samples) * 1000 / sum(samples),
            }
        ),
    )
