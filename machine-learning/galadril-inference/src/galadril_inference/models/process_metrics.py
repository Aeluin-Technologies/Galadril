"""Event measures and explicit candidate constraints on admitted observations."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field

from galadril_inference.partition.contracts import ResultRow

from .process_events import Event
from .process_policy import Policy, integer


@dataclass(slots=True)
class Diagnostics:
    """Summarize like deviations without repeating a row for every incidence."""

    rows: dict[tuple[str, str], ResultRow] = field(default_factory=dict)
    violations: int = 0

    def add(
        self,
        kind: str,
        subject: str,
        example: str,
        value: float = 1,
        unit: str = "count",
        status: str = "observed",
    ) -> None:
        """Count infractions or retain the largest threshold exceedance and witness."""
        key = (kind, subject)
        previous = self.rows.get(key)
        count = 1
        if previous:
            count += integer(previous["occurrences"])
            if float(previous["value"]) >= value:
                previous["occurrences"] = count
                return
        if len(self.rows) >= 512 and not previous:
            raise ValueError("Too many distinct process constraints")
        self.rows[key] = dict(
            kind=kind,
            subject=subject,
            example=example,
            value=float(value),
            unit=unit,
            status=status,
            occurrences=count,
        )

    def violation(self, kind: str, subject: str, example: str) -> None:
        """Register a failed declared rule in the current observed scope."""
        self.violations += 1
        self.add(kind, subject, example)


def totals(events: Sequence[Event], policy: Policy) -> ResultRow:
    """Sum reported occurrences once, independently of object cardinality."""
    row: ResultRow = {"events": len(events)}
    if "start_ms" in policy.roles:
        row["processing_ms"] = integer(sum(e.end - e.start for e in events))
    if "ready_ms" in policy.roles:
        row["waiting_ms"] = integer(sum(e.start - e.ready for e in events))
    if "object_ready_ms" in policy.roles:
        row["synchronization_ms"] = integer(
            sum(max(e.readiness) - min(e.readiness) for e in events)
        )
    if policy.currency:
        row["cost_minor"] = integer(sum(e.cost for e in events))
        row["currency"] = policy.currency
    return row


def _occupancy(events: list[Event], queue: bool) -> tuple[int, int]:
    changes: dict[int, int] = defaultdict(int)
    for event in events:
        start, end = (
            (event.ready, event.start) if queue else (event.start, event.end)
        )
        changes[start] += 1
        changes[end] -= 1
    previous = busy = peak = active = 0
    for tick in sorted(changes):
        if active:
            busy += tick - previous
        active += changes[tick]
        peak = max(peak, active)
        previous = tick
    return peak, integer(busy)


def _excess_witness(events: list[Event], capacity: int) -> str:
    """Find a specific arrival exceeding capacity in start-time order."""
    from heapq import heappop, heappush

    active: list[int] = []
    for event in events:
        while active and active[0] <= event.start:
            heappop(active)
        if event.end > event.start:
            heappush(active, event.end)
        if len(active) > capacity:
            return event.key
    raise ValueError("Inconsistent peak occupancy")


def _load(
    events: list[Event],
    policy: Policy,
    resource: str,
    row: ResultRow,
    diagnostics: Diagnostics,
) -> None:
    if policy.capacity is None or policy.window is None:
        return
    start, end = policy.window
    duration = end - start
    capacity = policy.capacity
    work = integer(row["processing_ms"])
    load = work / (duration * capacity)
    row.update(capacity=capacity, utilization=load)
    example = events[0].key
    if integer(row["peak_active"]) > capacity:
        diagnostics.violation(
            "capacity_conflict", resource, _excess_witness(events, capacity)
        )
    if load >= policy.utilization_limit:
        diagnostics.add(
            "capacity_pressure", resource, example, load, "ratio", "candidate"
        )
    if policy.horizon:
        # Split work crossing the midpoint exactly, even for an odd window length.
        early = sum(
            max(0, min(2 * e.end, start + end) - 2 * e.start) for e in events
        )
        first = early / (duration * capacity)
        second = 2 * load - first
        forecast = max(
            0.0,
            second + (second - first) * (0.5 + 2 * policy.horizon / duration),
        )
        row.update(forecast_utilization=forecast, horizon_ms=policy.horizon)
        if forecast >= policy.utilization_limit:
            diagnostics.add(
                "projected_pressure",
                resource,
                example,
                forecast,
                "ratio",
                "estimate",
            )


def resources(
    events: Sequence[Event], policy: Policy, diagnostics: Diagnostics
) -> tuple[ResultRow, ...]:
    """Report only witnessed intervals and conditional constant-slot utilization."""
    by_resource: dict[str, list[Event]] = defaultdict(list)
    for event in events:
        if event.resource is not None:
            by_resource[event.resource].append(event)
        wait = event.start - event.ready
        if policy.wait_limit is not None and wait > policy.wait_limit:
            diagnostics.add(
                "wait_exceeded",
                event.activity,
                event.key,
                wait,
                "ms",
                "candidate",
            )
    result: list[ResultRow] = []
    for name, batch in sorted(by_resource.items()):
        row = totals(batch, policy)
        row["resource"] = name
        if "ready_ms" in policy.roles:
            row["queue_peak"] = _occupancy(batch, True)[0]
        if "start_ms" in policy.roles:
            peak, busy = _occupancy(batch, False)
            row.update(peak_active=peak, busy_ms=busy)
            _load(batch, policy, name, row, diagnostics)
        result.append(row)
    return tuple(result)
