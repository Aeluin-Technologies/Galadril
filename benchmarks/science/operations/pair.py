"""Compare complete load schedules from two independently verified test logs."""

import statistics
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt

_ROLES = (
    "intake",
    "acquisition_left",
    "acquisition_right",
    "vision-cpu-ingress",
    "vision-cpu-worker",
    "vision-cpu-command-worker",
    "vision-cpu-causal-worker",
)
_SCHEDULE = (
    ("solo_left", 42, ("left",)),
    ("solo_right", 42, ("right",)),
    ("concurrent", 74, ("left", "right")),
    ("staggered", 93, ("left", "right")),
    ("asymmetric", 114, ("left", "right")),
    ("restart", 150, ("right",)),
    ("recovery", 182, ("left", "right")),
)


class _Record(BaseModel):
    model_config = ConfigDict(
        strict=True, frozen=True, hide_input_in_errors=True, allow_inf_nan=False
    )


class _Capture(_Record, extra="forbid"):
    phase: str
    side: Literal["left", "right"]
    generation: PositiveInt
    offset: NonNegativeInt
    rows: PositiveInt
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    bytes: PositiveInt
    identities: PositiveInt
    window_observations: PositiveInt
    links: NonNegativeInt
    within_quarter_hour: bool | None = None
    bronze_ns: PositiveInt
    total_ns: PositiveInt

    def projection(self) -> tuple[int, int, int, int, str]:
        return self.generation, self.offset, self.rows, self.bytes, self.sha256


class _Counter(_Record):
    cpu_ns: NonNegativeInt | None
    peak_memory_bytes: NonNegativeInt | None
    periods: NonNegativeInt | None
    throttled_periods: NonNegativeInt | None
    missed: NonNegativeInt
    resets: NonNegativeInt
    interruption_scheduled: bool


class _Phase(_Record, extra="forbid"):
    runtime: str
    phase: str
    completed: bool
    window_ns: PositiveInt
    roles: dict[str, _Counter]


class Usage(_Record):
    """Cgroup totals over uninterrupted phases only. Missing deltas stay null."""

    cpu_ns: int | None
    peak_memory_bytes: int | None
    periods: int | None
    throttled_periods: int | None
    missed: int
    resets: int


class Latency(_Record):
    """Descriptive nanosecond statistics across the eleven heterogeneous deliveries."""

    mean: float
    median: float
    maximum: int


class Schedule(_Record):
    """Load evidence only. Browser and final test status require separate checks."""

    bronze_ns: Latency
    total_ns: Latency
    outside_quarter_hour: int | None
    overlap_lower_bound_ns: dict[str, int]
    roles: dict[str, Usage]


class Comparison(_Record):
    """Aggregate timings and resource counters for matching transport projections."""

    rows: int
    local: Schedule
    ray: Schedule


def _total(values: Iterable[int | None]) -> int | None:
    total = 0
    for value in values:
        if value is None:
            return None
        total += value
    return total


def _usage(samples: list[_Counter]) -> Usage:
    missed = sum(s.missed for s in samples)
    resets = sum(s.resets for s in samples)
    complete = not (missed or resets)
    return Usage(
        missed=missed,
        resets=resets,
        cpu_ns=_total(s.cpu_ns for s in samples) if complete else None,
        peak_memory_bytes=max(
            (
                s.peak_memory_bytes
                for s in samples
                if s.peak_memory_bytes is not None
            ),
            default=None,
        ),
        periods=_total(s.periods for s in samples) if complete else None,
        throttled_periods=_total(s.throttled_periods for s in samples)
        if complete
        else None,
    )


def _latency(values: list[int]) -> Latency:
    return Latency(
        mean=statistics.fmean(values),
        median=float(statistics.median(values)),
        maximum=max(values),
    )


@dataclass(frozen=True)
class _Trial:
    batches: dict[tuple[str, str], _Capture]
    phases: list[_Phase]

    def summary(self) -> Schedule:
        rows = self.batches.values()
        flags = [r.within_quarter_hour for r in rows]
        # Both intervals lie inside the sampler's monotonic clock window.
        # Their union cannot exceed that window, even with sampler overhead.
        overlap: dict[str, int] = {}
        for phase in self.phases:
            left = self.batches.get((phase.phase, "left"))
            right = self.batches.get((phase.phase, "right"))
            if left and right:
                overlap[phase.phase] = max(
                    0, left.total_ns + right.total_ns - phase.window_ns
                )
        return Schedule(
            overlap_lower_bound_ns=overlap,
            bronze_ns=_latency([r.bronze_ns for r in rows]),
            total_ns=_latency([r.total_ns for r in rows]),
            outside_quarter_hour=None if None in flags else flags.count(False),
            roles={
                name: _usage(
                    [p.roles[name] for p in self.phases if p.phase != "restart"]
                )
                for name in _ROLES
            },
        )


def _validate(
    phase: _Phase, captures: list[_Capture], index: int, size: int, runtime: str
) -> None:
    name, offset, sides = _SCHEDULE[index]
    if (
        phase.runtime != runtime
        or not phase.completed
        or phase.phase != name
        or set(phase.roles) != set(_ROLES)
        or sorted(c.side for c in captures) != list(sides)
    ):
        raise ValueError("Invalid resource window or lane coverage")
    for role, sample in phase.roles.items():
        if sample.interruption_scheduled != (
            name == "restart" and role == "acquisition_left"
        ):
            raise ValueError("Unexpected interruption")
    for row in captures:
        expected = (
            size * 2 if name == "asymmetric" and row.side == "left" else size
        )
        if (
            row.phase != name
            or row.offset != offset
            or row.rows != expected
            or not row.bronze_ns <= row.total_ns <= phase.window_ns
        ):
            raise ValueError("Invalid workload or clock order")


def _trial(lines: Iterable[str], runtime: str) -> _Trial:
    trial = _Trial({}, [])
    pending: list[_Capture] = []
    size = 0
    for line in lines:
        if not line.startswith(("SCIENCE_CAPTURE ", "SCIENCE_RESOURCES ")):
            continue
        if len(line) > 16_384 or len(trial.phases) >= len(_SCHEDULE):
            raise ValueError("Excess schedule evidence")
        kind, _, record = line.partition(" ")
        if kind == "SCIENCE_CAPTURE":
            if len(pending) >= 2:
                raise ValueError("Unexpected capture")
            pending.append(_Capture.model_validate_json(record))
            continue
        phase = _Phase.model_validate_json(record)
        if not trial.phases:
            if not pending or pending[0].rows not in (2, 16):
                raise ValueError("Unknown volume")
            size = pending[0].rows
        _validate(phase, pending, len(trial.phases), size, runtime)
        trial.phases.append(phase)
        for row in pending:
            trial.batches[row.phase, row.side] = row
        pending.clear()
    if len(trial.phases) != len(_SCHEDULE):
        raise ValueError("Incomplete load schedule")
    return trial


def compare(local: Iterable[str], ray: Iterable[str]) -> Comparison:
    """Reject incomplete schedules and unequal inputs before computing aggregates."""
    left = _trial(local, "rust-local")
    right = _trial(ray, "rust-ray-managed")
    if any(
        row.projection() != right.batches[key].projection()
        for key, row in left.batches.items()
    ):
        raise ValueError("Different transport projections")
    return Comparison(
        rows=sum(r.rows for r in left.batches.values()),
        local=left.summary(),
        ray=right.summary(),
    )


def workflow_report(lines: Iterable[str], engine: str, passed: bool) -> str:
    """Render bounded capture counts. Only Bazel success confirms Studio and teardown."""
    runtime = {"local": "rust-local", "ray": "rust-ray-managed"}[engine]
    records: list[str] = []
    skipped = False
    for line in lines:
        if "Amarth causal run did not succeed: skipped" in line:
            skipped = True
        if line.startswith(("SCIENCE_CAPTURE ", "SCIENCE_RESOURCES ")):
            if len(records) >= 18 or len(line) > 16384:
                raise ValueError("Unexpected schedule evidence")
            records.append(line)
    captures: dict[tuple[str, str], _Capture] = {}
    if passed:
        captures = _trial(records, runtime).batches
    else:
        for record in records:
            if record.startswith("SCIENCE_CAPTURE "):
                capture = _Capture.model_validate_json(record.partition(" ")[2])
                key = capture.phase, capture.side
                if key in captures:
                    raise ValueError("Duplicate batch")
                captures[key] = capture
    table = [
        f"### {'✅ PASSED' if passed else '❌ FAILED'} · {engine.upper()} · causRCA + CausalRivers",
        "",
        "| Phase        | causRCA rows | CausalRivers rows |",
        "| :----------- | -----------: | ----------------: |",
    ]
    total = 0
    for phase, offset, sides in _SCHEDULE:
        counts: dict[str, str] = {}
        for side in sides:
            expected = 32 if (phase, side) == ("asymmetric", "left") else 16
            row = captures.pop((phase, side), None)
            if row is not None:
                if row.offset != offset or row.rows != expected:
                    raise ValueError("Unexpected standard batch")
                total += row.rows
            counts[side] = f"{row.rows if row else 0} / {expected}"
        table.append(
            f"| {phase:<12} | {counts.get('left', '—'):>12} | {counts.get('right', '—'):>17} |"
        )
    if captures:
        raise ValueError("Unexpected lane")
    table.extend(
        [
            "",
            f"**Rows verified through analytics** {total} / 192  ",
            "**Studio and teardown** "
            + ("passed" if passed else "unconfirmed"),
        ]
    )
    if skipped:
        table.append("\nAmarth returned a skipped causal run.")
    return "\n".join(table)
