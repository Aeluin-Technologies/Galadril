"""Run a sealed wind design in fixed lanes, then verify decisions against withheld passages."""

from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from time import perf_counter_ns, process_time_ns

from amarth.knowledge.sequential import Monitor, Policy, Spend, Step, allocate
from pydantic import TypeAdapter
from science.causal_memory.wind_input import (
    Experiment,
    Row,
    load,
    load_observed,
)
from science.causal_memory.wind_oracle import verify
from science.causal_memory.wind_prior import SENSORS, advice
from science.evidence import publish

_THRESHOLD = 3360
_MASKS = ("neutral", "guided", "rotated")
type Targets = tuple[int, ...]
type Subjects = tuple[Experiment, ...]
type Hits = tuple[int | None, ...]


class Plan(Enum):
    """The only two admissible budget and source bindings."""

    ORIGINAL = 50
    DESCRIPTIVE = 49

    @property
    def limit(self) -> int:
        """Use the same number of guaranteed rows in every protocol."""
        return 28 * self.value


@dataclass(frozen=True, slots=True)
class Clock:
    """Wall and own-process CPU times in nanoseconds, excluding child CPU."""

    wall: int
    cpu: int

    @classmethod
    def start(cls) -> "Clock":
        """Sample monotonic counters within this worker."""
        return cls(perf_counter_ns(), process_time_ns())

    def elapsed(self) -> "Clock":
        """Measure one completed stage."""
        return Clock(
            perf_counter_ns() - self.wall, process_time_ns() - self.cpu
        )


@dataclass(frozen=True, slots=True)
class Lane:
    """One fixed mask, policy and clock in opaque tie order."""

    mask: str
    policy: Policy
    spend: tuple[Spend, ...]
    timing: Clock


def reveal(
    rows: tuple[Row, ...],
    candidates: Targets,
    lag: bool,
    policy: Policy,
    plan: Plan = Plan.ORIGINAL,
) -> Iterator[Step]:
    """Present one row at a time. Only fixed blocks pay beyond first passage."""
    monitor = Monitor(len(SENSORS), candidates)
    previous: tuple[float, ...] | None = None
    crossed = False
    for t, (label, response) in enumerate(rows, 1):
        values = previous if lag else response
        previous = response
        priority = 0.0
        if not crossed and values is not None:
            monitor.update(label, values)
            crossed = monitor.wealth >= _THRESHOLD
            if not crossed and policy == Policy.FORECAST and t >= plan.value:
                priority = monitor.priority(_THRESHOLD)
        yield Step(crossed, priority)


def _run(
    subjects: Subjects,
    choices: tuple[Targets, ...],
    lag: bool,
    mask: str,
    policy: Policy,
    plan: Plan,
) -> Lane:
    start = Clock.start()
    streams = tuple(
        reveal(subject.rows, indices, lag, policy, plan)
        for subject, indices in zip(subjects, choices, strict=True)
    )
    spent = allocate(streams, plan.value, policy)
    return Lane(mask, policy, spent, start.elapsed())


def _buy(prices: list[int], budget: int) -> int:
    for i, price in enumerate(sorted(prices)):
        if price > budget:
            return i
        budget -= price
    return len(prices)


def ceiling(hits: Hits, plan: Plan = Plan.ORIGINAL) -> tuple[int, int]:
    """Maximum counts with foresight, unrestricted and protecting all blocks."""
    prices = [t for t in hits if t is not None]
    savings = sum(plan.value - t for t in prices if t <= plan.value)
    late = [t - plan.value for t in prices if t > plan.value]
    protected = len(prices) - len(late) + _buy(late, savings)
    return _buy(prices, len(hits) * plan.value), protected


def _audit(lane: Lane, hits: Hits, subjects: Subjects, plan: Plan) -> None:
    total = sum(entry.cost for entry in lane.spend)
    open_path = False
    for entry, hit, subject in zip(lane.spend, hits, subjects, strict=True):
        if entry.rejected != (hit is not None and hit <= entry.cost):
            raise ArithmeticError("Decision inconsistent with paid prefix")
        if (
            not min(plan.value, hit or plan.value)
            <= entry.cost
            <= len(subject.rows)
        ):
            raise ArithmeticError("Unprotected block or overdrawn protocol")
        if lane.policy == Policy.FIXED:
            if entry.cost != plan.value:
                raise ArithmeticError("Unequal fixed spend")
        elif entry.rejected and entry.cost != hit:
            raise ArithmeticError("Charged past rejection")
        open_path |= not entry.rejected and entry.cost < len(subject.rows)
    if total > plan.limit or (open_path and total != plan.limit):
        raise ArithmeticError("Invalid observation spend")


def _passage(
    subject: Experiment, indices: Targets, lag: bool, plan: Plan
) -> int | None:
    path = reveal(subject.rows[: plan.limit], indices, lag, Policy.FIXED, plan)
    return next((i for i, step in enumerate(path, 1) if step.rejected), None)


@dataclass(frozen=True, slots=True)
class Study:
    """All policies complete before opening the oracle for this clock."""

    lag: bool
    lanes: tuple[Lane, ...]
    passages: dict[str, Hits]
    ceilings: dict[str, tuple[int, int]]
    oracle_time: Clock


def study(
    subjects: Subjects,
    guided: tuple[Targets, ...],
    lag: bool,
    plan: Plan = Plan.ORIGINAL,
) -> Study:
    """Check the fixed set of policies without selecting a winner."""
    rotated = tuple(
        tuple((i + 1) % len(SENSORS) for i in indices) for indices in guided
    )
    options: dict[str, tuple[Targets, ...]] = dict(
        zip(_MASKS, (((),) * len(subjects), guided, rotated), strict=True)
    )
    lanes = tuple(
        _run(subjects, choices, lag, mask, policy, plan)
        for mask, choices in options.items()
        for policy in Policy
    )
    start = Clock.start()
    hits = {
        mask: tuple(
            _passage(subject, indices, lag, plan)
            for subject, indices in zip(subjects, choices, strict=True)
        )
        for mask, choices in options.items()
    }
    for i, subject in enumerate(subjects):
        verify(
            subject.rows[: plan.limit],
            guided[i],
            lag,
            (hits["neutral"][i], hits["guided"][i], hits["rotated"][i]),
        )
    for lane in lanes:
        _audit(lane, hits[lane.mask], subjects, plan)
    return Study(
        lag,
        lanes,
        hits,
        {mask: ceiling(values, plan) for mask, values in hits.items()},
        start.elapsed(),
    )


@dataclass(frozen=True, slots=True)
class Result:
    """Shared costs and two separately initialized clocks."""

    plan: Plan
    projection: Clock
    delivery: Clock
    studies: tuple[Study, ...]


def report(plan: Plan) -> None:
    """Publish aggregate-ready costs, decisions and independent prefix checks."""
    start = Clock.start()
    if type(plan) is not Plan:
        raise ValueError("Invalid wind plan")
    reader = load if plan == Plan.ORIGINAL else load_observed
    inputs = reader(
        Path("benchmarks/science/causal_memory/wind.zip").read_bytes()
    )
    subjects = tuple(inputs[key] for key in sorted(inputs))
    if (
        len(subjects) * plan.value != plan.limit
        or min(len(s.rows) for s in subjects) < plan.value
    ):
        raise ValueError("Invalid protocol budget")
    projection = start.elapsed()
    start = Clock.start()
    guided = tuple(advice(s.source) for s in subjects)
    delivery = start.elapsed()
    studies = tuple(study(subjects, guided, lag, plan) for lag in (False, True))
    result = Result(plan, projection, delivery, studies)
    publish(
        "wind.json" if plan == Plan.ORIGINAL else "wind49.json",
        TypeAdapter(Result).dump_json(result) + b"\n",
    )


if __name__ == "__main__":
    report(Plan.ORIGINAL)
