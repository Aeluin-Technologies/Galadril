"""Single-process Linux counters for the isolated source projection control."""

import resource
import time
from dataclasses import dataclass
from pathlib import Path


def _io_counter(key: str) -> int | None:
    try:
        for line in (
            Path("/proc/self/io").read_text(encoding="ascii").splitlines()
        ):
            name, _, value = line.partition(":")
            if name == key:
                return int(value)
    except (OSError, ValueError):
        return None
    return None


def _difference(first: int | None, last: int | None) -> int | None:
    return (
        None if first is None or last is None or last < first else last - first
    )


@dataclass(frozen=True, slots=True)
class Measurement:
    """One action's counters, preserving unavailable process I/O as unknown."""

    wall_ns: int
    cpu_ns: int
    process_peak_rss_kib: int
    written: int
    process_write_bytes: int | None
    process_writes: int | None


class Clock:
    """Measure one action through serialization and synchronization."""

    def __init__(self) -> None:
        self._bytes = _io_counter("write_bytes")
        self._writes = _io_counter("syscw")
        self._cpu = time.process_time_ns()
        self._start = time.monotonic_ns()

    def finish(self, written: int) -> Measurement:
        """Return elapsed wall and process CPU and Linux process high-water RSS."""
        return Measurement(
            time.monotonic_ns() - self._start,
            time.process_time_ns() - self._cpu,
            resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            written,
            _difference(self._bytes, _io_counter("write_bytes")),
            _difference(self._writes, _io_counter("syscw")),
        )
