"""Run one private diagnostic on Linux and preserve complete worker evidence."""

import csv
import hashlib
import json
import os
import platform
import resource
import subprocess
import sys
import time
from pathlib import Path
from statistics import median
from typing import TextIO

_OPERATIONS = (
    "population",
    "insert",
    "correct",
    "contradict",
    "unchanged",
    "retract_source",
    "delete",
    "clear",
)
_SEEDS = 10_000


def summarize(stream: TextIO) -> dict[str, dict[str, float]]:
    """Check exact denominator before aggregating paired per-operation costs."""
    rows = csv.reader(stream, strict=True)
    if next(rows, None) != [
        "seed",
        "operation",
        "reference_verify_ns",
        "revise_ns",
    ]:
        raise ValueError("Unexpected comparison schema")
    timings: dict[str, list[tuple[int, int]]] = {op: [] for op in _OPERATIONS}
    for seed, op, full, revised in rows:
        if (
            op not in timings
            or int(seed) != len(timings[op])
            or int(seed) >= _SEEDS
        ):
            raise ValueError("Unexpected trial identity")
        pair = int(full), int(revised)
        if min(pair) < 0:
            raise ValueError("Negative duration")
        timings[op].append(pair)
    if any(len(pairs) != _SEEDS for pairs in timings.values()):
        raise ValueError("Incomplete paired series")
    return {
        op: {
            "count": len(pairs),
            "full_ns": median(full for full, _ in pairs),
            "revised_ns": median(revised for _, revised in pairs),
            "paired_delta_ns": median(
                revised - full for full, revised in pairs
            ),
        }
        for op, pairs in timings.items()
    }


def _counter(name: str) -> str | None:
    try:
        return (Path("/sys/fs/cgroup") / name).read_text().strip()[:2048]
    except OSError:
        return None


def _worker(directory: Path) -> dict[str, str | int | None]:
    model = next(
        (
            line.split(":", 1)[1].strip()
            for line in Path("/proc/cpuinfo").read_text().splitlines()
            if line.startswith("model name") and ":" in line
        ),
        None,
    )
    disk = os.statvfs(directory)
    return {
        "machine": platform.machine(),
        "kernel": platform.release(),
        "cpu": model,
        "affinity": len(os.sched_getaffinity(0)),
        "quota": _counter("cpu.max"),
        "cpu_stat": _counter("cpu.stat"),
        "memory_limit": _counter("memory.max"),
        "memory_peak": _counter("memory.peak"),
        "swap_limit": _counter("memory.swap.max"),
        "io": _counter("io.stat"),
        "bytes_available": disk.f_frsize * disk.f_bavail,
        "bytes_total": disk.f_frsize * disk.f_blocks,
    }


def main(binary: Path) -> None:
    """Emit the raw pairs and resource readings as Bazel test outputs."""
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise RuntimeError("The reference worker requires Linux x86-64")
    root = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"])
    target = root / "paired.csv"
    before = _worker(root)
    with target.open("xb") as output:
        start = time.monotonic_ns()
        subprocess.run(
            [binary.resolve(strict=True)],
            stdout=output,
            check=True,
            timeout=600,
        )
        elapsed = time.monotonic_ns() - start
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    after = _worker(root)
    with target.open(encoding="ascii") as samples:
        summary = summarize(samples)
    with target.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    result = json.dumps(
        {
            "wall_ns": elapsed,
            "user_s": usage.ru_utime,
            "system_s": usage.ru_stime,
            "peak_rss_kib": usage.ru_maxrss,
            "block_in": usage.ru_inblock,
            "block_out": usage.ru_oublock,
            "before": before,
            "after": after,
            "sha256": digest,
            "bytes": target.stat().st_size,
            "samples": summary,
        },
        sort_keys=True,
    )
    (root / "worker.json").write_text(result, encoding="utf-8")
    print(result)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
