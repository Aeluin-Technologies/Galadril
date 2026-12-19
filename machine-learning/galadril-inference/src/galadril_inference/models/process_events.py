"""Admit projected columns by role, independently of upstream GOL property names."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Self

from galadril_inference.partition.contracts import Cell

from .process_policy import Policy as Policy
from .process_policy import integer as integer
from .process_policy import text as text


def _tick(value: str) -> int:
    """Decode canonical decimal ticks from a published GOL list of strings."""
    if not re.fullmatch(r"0|-?[1-9][0-9]{0,15}", value):
        raise ValueError("Invalid object readiness tick")
    return integer(int(value))


@dataclass(frozen=True, slots=True)
class Event:
    """One occurrence, counted once even when many objects participate."""

    key: str
    activity: str
    objects: tuple[str, ...]
    end: int
    start: int
    ready: int
    resource: str | None
    cost: int
    state: str | tuple[str, ...] | None
    types: tuple[str, ...] = ()
    qualifiers: tuple[str, ...] = ()
    readiness: tuple[int, ...] = ()

    def state_of(self, identity: str) -> str | None:
        """Resolve the state recorded at this event for this linked object."""
        return (
            self.state[self.objects.index(identity)]
            if isinstance(self.state, tuple)
            else self.state
        )

    @classmethod
    def read(
        cls, policy: Policy, features: tuple[str, ...], row: Mapping[str, Cell]
    ) -> Self:
        """Bind ordered feature roles without coercing timestamps or inventing durations."""
        values = dict(
            zip(policy.roles, (row[key] for key in features), strict=True)
        )
        links = values["objects"]
        objects = (
            tuple(map(text, links))
            if isinstance(links, tuple)
            else (text(links),)
        )
        if (
            not objects
            or len(objects) > 32
            or len(set(objects)) != len(objects)
        ):
            raise ValueError("Invalid object membership")

        def labels(role: str) -> tuple[str, ...]:
            raw = values.get(role)
            if raw is None:
                return ()
            if not isinstance(raw, tuple) or len(raw) != len(objects):
                raise ValueError(
                    "Membership attributes must align with object IDs"
                )
            return tuple(map(text, raw))

        state = values.get("state")
        if (
            state is not None
            and not isinstance(state, tuple)
            and len(objects) != 1
        ):
            raise ValueError("Joint events require per-object states")
        end = integer(values["end_ms"])
        start = integer(values.get("start_ms", end))
        ready = integer(values.get("ready_ms", start))
        readiness = tuple(_tick(value) for value in labels("object_ready_ms"))
        if readiness and (
            max(readiness) > ready
            or (policy.window and min(readiness) < policy.window[0])
        ):
            raise ValueError("Inconsistent object readiness")
        if not ready <= start <= end:
            raise ValueError("Invalid lifecycle")
        if (
            policy.window
            and not policy.window[0] <= ready <= end < policy.window[1]
        ):
            raise ValueError("Incomplete observation window")
        cost = integer(values.get("cost_minor", 0))
        if cost < 0:
            raise ValueError("Expected nonnegative cost")
        return cls(
            text(values["event"]),
            text(values["activity"]),
            objects,
            end,
            start,
            ready,
            text(values["resource"]) if "resource" in values else None,
            cost,
            labels("state")
            if isinstance(state, tuple)
            else text(state)
            if state is not None
            else None,
            labels("object_types"),
            labels("qualifiers"),
            readiness,
        )
