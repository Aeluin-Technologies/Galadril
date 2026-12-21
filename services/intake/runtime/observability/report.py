"""Bound the load measurement to confirmed, independently verified deliveries."""

import os
import stat
import sys
from itertools import pairwise
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Point(BaseModel):
    """One Linux CPU and RSS observation across the worker and Rust child."""

    model_config = ConfigDict(
        strict=True, extra="forbid", hide_input_in_errors=True
    )
    ms: int
    ticks: int = Field(ge=0)
    hz: int = Field(gt=0)
    rss: int = Field(gt=0)


class Receipt(BaseModel):
    """One event in the private authority's synthetic object journal."""

    model_config = ConfigDict(
        strict=True, extra="forbid", hide_input_in_errors=True
    )
    slot: int = Field(ge=0, le=45)
    phase: str
    ms: int


def elapsed(rows: list[Receipt], before: list[Receipt]) -> list[int]:
    """Validate all decisions, then time read through publication receipt."""
    split = len(before)
    if rows[:split] != before:
        raise ValueError("Receipt history changed across restart")
    if [(r.slot, r.phase) for r in before if r.slot >= 44] != [
        (44, "failed"),
        (45, "denied"),
    ]:
        raise ValueError("Both siblings must be attempted before restart")
    replay = rows[split:]
    if (
        len(replay) < 4
        or any(r.slot != 44 for r in replay[:-1])
        or replay[-1].slot != 45
    ):
        raise ValueError("Incomplete or reordered replay")
    ledger: dict[int, list[Receipt]] = {slot: [] for slot in range(46)}
    for row in rows:
        ledger[row.slot].append(row)
    for slot, records in ledger.items():
        phases = [record.phase for record in records]
        if slot in (40, 41):
            valid = phases == ["denied"]
        elif slot in (42, 43):
            valid = phases == ["read", "rejected"]
        elif slot == 45:
            valid = phases == ["denied", "denied"]
        else:
            prefix = ["failed", "read"] if slot == 44 else ["read"]
            renewals = phases.count("publish")
            valid = renewals > 0 and phases == prefix + [
                "publish"
            ] * renewals + ["published"]
        if not valid:
            raise ValueError("Missing or duplicate authority decision")
    if any(b.ms < a.ms for a, b in pairwise(rows)):
        raise ValueError("Authority timestamps moved backwards")
    return [ledger[n][-1].ms - ledger[n][0].ms for n in range(3, 40)]


def resources(points: list[Point], start: int, end: int) -> tuple[float, int]:
    """Bracket the burst with real CPU samples and return sampled peak RSS."""
    for previous, current in pairwise(points):
        if (
            previous.ms >= current.ms
            or previous.ticks > current.ticks
            or previous.hz != current.hz
        ):
            raise ValueError("Non-monotonic process samples")
    before = [p for p in points if p.ms <= start]
    after = [p for p in points if p.ms >= end]
    if not before or not after or start >= end:
        raise ValueError("Incomplete process samples")
    first, last = before[-1], after[0]
    if last.ticks <= first.ticks:
        raise ValueError("Invalid process counters")
    if start - first.ms > 1000 or last.ms - end > 1000:
        raise ValueError("Sampling skew exceeded one second")
    window = [p for p in points if first.ms <= p.ms <= last.ms]
    if any(b.ms - a.ms > 1000 for a, b in pairwise(window)):
        raise ValueError("Process sampling stalled during burst")
    rss = max(p.rss for p in window)
    return (last.ticks - first.ticks) / first.hz, rss


def _lines(
    name: Literal["receipts", "before-replay", "samples"],
) -> list[bytes]:
    """Read only regular files in the harness's private working directory."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Expected a regular observation log")
        return stream.read().splitlines()


def read_receipts(*, before_replay: bool = False) -> list[Receipt]:
    """Load the checkpoint or final journal from the private run directory."""
    return [
        Receipt.model_validate_json(line)
        for line in _lines("before-replay" if before_replay else "receipts")
        if line != b"ready"
    ]


def _main() -> None:
    start = int(sys.argv[1])
    rows = read_receipts()
    samples = [Point.model_validate_json(line) for line in _lines("samples")]
    timings = sorted(elapsed(rows, read_receipts(before_replay=True)))
    end = next(
        row.ms for row in rows if row.slot == 39 and row.phase == "published"
    )
    cpu, rss = resources(samples, start, end)
    quantiles = " ".join(
        f"p{q}_ms={timings[(len(timings) * q - 1) // 100]}"
        for q in (50, 95, 99)
    )
    print(
        f"burst_frames=76 burst_ms={end - start} fps={76000 / (end - start):.2f} "
        f"cpu_s={cpu:.3f} peak_rss_bytes={rss} n={len(timings)} {quantiles}"
    )


if __name__ == "__main__":
    _main()
