"""Recover interval orders on object memberships, without linearizing ties."""

import json
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from heapq import heappop, heappush
from itertools import groupby

from .process_events import Event
from .process_policy import integer


@dataclass(frozen=True, slots=True)
class Step:
    """Immediate predecessors, witnessed overlaps and unresolved time ties."""

    event: Event
    follows: tuple[Event, ...]
    concurrent: tuple[Event, ...]
    tied: tuple[Event, ...]
    repeat: bool


@dataclass(frozen=True, slots=True)
class Trace:
    """A variant records the observed order, independently of event IDs."""

    steps: tuple[Step, ...]
    variant: str
    path: str
    duration: int


@dataclass(slots=True)
class Budget:
    """Bound relation construction across all objects in one comparison."""

    remaining: int = 262144

    def charge(self, size: int) -> None:
        """Fail the complete scope before allocating an excessive frontier."""
        self.remaining -= size
        if self.remaining < 0:
            raise ValueError("Process relation budget exceeded")


def _steps(events: list[Event], budget: Budget) -> tuple[Step, ...]:
    pending: list[tuple[int, int, str, Event]] = []
    active: dict[str, Event] = {}
    frontier: list[Event] = []
    seen: set[str] = set()
    result: list[Step] = []
    ordered = sorted(events, key=lambda e: (e.start, e.end, e.activity, e.key))
    for start, items in groupby(ordered, key=lambda e: e.start):
        while pending and pending[0][0] <= start:
            _, _, _, finished = heappop(pending)
            active.pop(finished.key, None)
            budget.charge(len(frontier))
            frontier = [
                e
                for e in frontier
                if e.end > finished.start or e.start == finished.start
            ]
            frontier.append(finished)
            seen.add(finished.activity)
        points: list[Event] = []
        for event in items:
            budget.charge(len(active) + len(frontier) + len(points))
            overlapping = tuple(active.values()) if event.end > start else ()
            tied = (
                tuple(points)
                if event.end > start
                else (*points, *active.values())
            )
            result.append(
                Step(
                    event,
                    tuple(frontier),
                    overlapping,
                    tied,
                    event.activity in seen,
                )
            )
            heappush(pending, (event.end, event.start, event.key, event))
            if event.end > start:
                active[event.key] = event
            else:
                points.append(event)
    return tuple(result)


def _signature(steps: tuple[Step, ...]) -> str:
    """Encode the nested predecessor sets of an interval order.

    Each event gets its predecessor-set rank and the first rank at which it
    becomes a predecessor. The ordered pair recovers every precedence edge,
    even for different DAGs sharing the same display layers.
    """
    starts = [s.event.start for s in steps]
    boundaries = [0] * (len(steps) + 1)
    first: list[int] = []
    for step in steps:
        e = step.event
        index = max(bisect_left(starts, e.end), bisect_right(starts, e.start))
        first.append(index)
        boundaries[index] = 1
    rank = 0
    for i, increment in enumerate(boundaries):
        rank += increment
        boundaries[i] = rank
    labels = sorted(
        (s.event.activity, boundaries[i], boundaries[first[i]])
        for i, s in enumerate(steps)
    )
    return sha256(json.dumps(labels, ensure_ascii=False).encode()).hexdigest()


def reconstruct(events: list[Event], budget: Budget) -> Trace:
    """Use end <= start with strictly earlier start. A point cannot prove overlap."""
    steps = _steps(events, budget)
    levels: dict[str, int] = {}
    layers: dict[int, list[str]] = defaultdict(list)
    for step in steps:
        depth = 1 + max((levels[e.key] for e in step.follows), default=0)
        levels[step.event.key] = depth
        layers[depth].append(step.event.activity)
    signature = _signature(steps)
    path = " → ".join(" / ".join(sorted(layers[i])) for i in sorted(layers))
    if len(path) > 256:
        path = f"{len(steps)} events / {len(layers)} layers / {signature}"
    return Trace(
        steps,
        signature,
        path,
        integer(max(e.end for e in events) - steps[0].event.start),
    )
