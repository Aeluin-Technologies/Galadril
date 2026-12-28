"""Best-effort private worker counters. Missing limits remain unknown."""

import json
import os
import resource
import shutil
from pathlib import Path
from time import monotonic_ns, process_time_ns


def percentiles(values: list[int]) -> dict[str, int]:
    """Nearest-rank percentiles, in the same units as the samples."""
    ranked = sorted(values)
    if not ranked:
        raise ValueError("No measurements")
    return {
        f"p{p}": ranked[(len(values) * p + 99) // 100 - 1] for p in (50, 95, 99)
    }


def _read(path: Path) -> str | None:
    try:
        return path.read_text()[:4096].strip()
    except OSError:
        return None


def sample() -> dict[str, object]:
    """Capture process, visible VM and cgroup-v2 root separately."""
    root = Path("/sys/fs/cgroup")
    memory = _read(Path("/proc/meminfo")) or ""
    return {
        "at_ns": monotonic_ns(),
        "client_cpu_ns": process_time_ns(),
        "client_maxrss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "affinity_cpus": len(os.sched_getaffinity(0)),
        "vm_cpu_ticks": (_read(Path("/proc/stat")) or "").splitlines()[:1],
        "ticks_per_second": os.sysconf("SC_CLK_TCK"),
        "kernel": os.uname().release,
        "cpu_model": next(
            (
                line.split(":", 1)[1].strip()
                for line in (_read(Path("/proc/cpuinfo")) or "").splitlines()
                if line.startswith("model name")
            ),
            None,
        ),
        "vm_memory": [
            line
            for line in memory.splitlines()
            if line.startswith(("MemTotal:", "MemAvailable:", "SwapTotal:"))
        ],
        "client_io": _read(Path("/proc/self/io")),
        "scratch_free": shutil.disk_usage(os.environ["TEST_TMPDIR"]).free,
        "visible_cgroup_v1": {
            name: _read(root / name)
            for name in (
                "memory/memory.limit_in_bytes",
                "memory/memory.max_usage_in_bytes",
                "memory/memory.usage_in_bytes",
                "cpu/cpu.cfs_quota_us",
                "cpu/cpu.cfs_period_us",
                "cpuacct/cpuacct.usage",
            )
        },
        "visible_cgroup": {
            name: _read(root / name)
            for name in (
                "cpu.max",
                "cpu.stat",
                "cpuset.cpus.effective",
                "memory.max",
                "memory.current",
                "memory.peak",
                "memory.events",
                "memory.swap.max",
                "io.stat",
            )
        },
    }


def emit(name: str, data: object) -> None:
    """Checkpoint private aggregate reports as each phase completes."""
    path = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"]) / f"{name}.json"
    path.write_text(json.dumps(data, sort_keys=True, allow_nan=False))
