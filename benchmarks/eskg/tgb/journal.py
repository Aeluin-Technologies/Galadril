"""Private streaming cross-check against the actual ESKG journal."""

import json
import resource
import subprocess
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryFile
from time import monotonic_ns

import numpy as np

from eskg.tgb.temporal import CUTS, Event


def _check(
    raw: bytes, base: dict[int, list[Event]], count: int, affected: int
) -> None:
    if len(raw) % 48:
        raise ValueError("Incomplete journal row")
    rows = np.frombuffer(raw, dtype=">i8").reshape((-1, 6))
    if not np.isin(rows[:, 0], CUTS).all():
        raise ValueError("Unknown journal cut")
    for tick in CUTS:
        # Derive the entire expected bag from the independently parsed source.
        expected: list[Event] = []
        for rank, events in enumerate(base.values()):
            if rank >= affected or tick == 5:
                expected.extend(events)
                continue
            first = events[0]
            instant, ordinal, src, dst, kind = first
            expected.extend(events[1:])
            expected.append((instant, count + rank + 1, src, dst, kind))
            if tick == 20:
                expected.append((instant - 1, ordinal, src, dst, kind))
            elif tick != 12:
                expected.append(first)
        actual = rows[rows[:, 0] == tick, 1:]
        actual = actual[np.argsort(actual[:, 1])]
        wanted = np.asarray(sorted(expected, key=lambda e: e[1]), dtype=">i8")
        if not np.array_equal(actual, wanted.reshape((-1, 5))):
            raise ValueError("Journal and source history disagree")


def verify(
    program: Path,
    source: Path,
    count: int,
    base: dict[int, list[Event]],
    affected: int,
) -> None:
    """Fail closed on any truncated, rejected, extra or different occurrence."""
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = monotonic_ns()
    with TemporaryFile() as output:
        with subprocess.Popen(
            [str(program)], stdin=subprocess.PIPE, stdout=output
        ) as child:
            if child.stdin is None:
                raise ValueError("Missing journal input")
            try:
                with child.stdin as stream, source.open("rb") as spool:
                    stream.write(
                        np.asarray(
                            [count, len(base), affected, *base], dtype=">u8"
                        ).tobytes()
                    )
                    copyfileobj(spool, stream, 1 << 20)
            except BrokenPipeError as error:
                raise ValueError("Rejected spool") from error
            if child.wait() != 0:
                raise ValueError("Journal rejected spool")
        elapsed = monotonic_ns() - start
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        size = output.tell()
        if size > 48 * len(CUTS) * (1_000_000 + 1024):
            raise ValueError("Journal result limit exceeded")
        output.seek(0)
        _check(output.read(size), base, count, affected)
    print(
        json.dumps(
            {
                "journal_input": count,
                "selected_occurrences": sum(map(len, base.values())),
                "positions": len(CUTS),
                "checked_occurrences": size // 48,
                "changed_lines": affected,
                "wall_ns": elapsed,
                "child_user_s": after.ru_utime - before.ru_utime,
                "child_system_s": after.ru_stime - before.ru_stime,
                "child_peak_rss_kib": after.ru_maxrss,
                "child_input_blocks": after.ru_inblock - before.ru_inblock,
                "child_output_blocks": after.ru_oublock - before.ru_oublock,
            }
        ),
        flush=True,
    )
