"""Sample only the two workload processes from a read-only PID observer."""

import os
import time
from pathlib import Path


def _sample() -> None:
    usage: dict[int, tuple[int, int]] = {}
    pair: tuple[int, int] | None = None
    for status in Path("/proc").glob("[0-9]*/stat"):
        try:
            prefix, _, data = status.read_text().rpartition(") ")
        except (FileNotFoundError, ProcessLookupError):
            continue
        pid = int(status.parent.name)
        fields = data.split()
        # /proc/pid/stat starts at field 3 after removing pid and comm.
        usage[pid] = int(fields[11]) + int(fields[12]), int(fields[21])
        if prefix.partition("(")[2] == "intake-bindings":
            if pair is not None:
                raise SystemExit("Duplicate binding process")
            pair = pid, int(fields[1])
    # Native Image and the JVM can rename their main thread. Identify the
    # consumer through the parent of the one private binding process.
    if pair is not None and pair[1] in usage:
        ticks = sum(usage[pid][0] for pid in pair)
        rss = sum(usage[pid][1] for pid in pair) * os.sysconf("SC_PAGE_SIZE")
        hz = os.sysconf("SC_CLK_TCK")
        ms = time.time_ns() // 1_000_000
        print(
            f'{{"ms":{ms},"ticks":{ticks},"hz":{hz},"rss":{rss}}}',
            flush=True,
        )


if __name__ == "__main__":
    while True:
        _sample()
        time.sleep(0.1)
