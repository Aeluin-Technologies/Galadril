"""Deterministic grouping with a strict bound on total row memberships."""

import math
from collections.abc import Callable, Iterator

from .contracts import Axis, Cell, Snapshot

type SpatialIndex = Callable[[float, float, int], str]
type Bucket = int | str


def _coordinate(value: Cell) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or abs(value) > 2**53
    ):
        raise ValueError("Invalid coordinate")
    return float(value)


def _memberships(
    axis: Axis,
    value: Cell,
    longitude: Cell | None,
    spatial: SpatialIndex | None,
) -> Iterator[Bucket]:
    if axis.kind == "time":
        if type(value) is not int or abs(value) > 2**53 or not axis.width:
            raise ValueError("Expected integer ticks")
        step = axis.stride or axis.width
        yield from range(
            ((value - axis.width) // step + 1) * step, value + 1, step
        )
    elif longitude is not None:
        y, x = _coordinate(value), _coordinate(longitude)
        if axis.kind == "grid" and axis.width:
            yield f"{math.floor(y / axis.width)},{math.floor(x / axis.width)}"
        elif (
            spatial
            and axis.resolution is not None
            and abs(y) <= 90
            and abs(x) <= 180
        ):
            yield spatial(y, x, axis.resolution)
        else:
            raise ValueError("H3 projection unavailable")
    elif isinstance(value, tuple) and axis.kind == "relation":
        yield from dict.fromkeys(value)
    elif isinstance(value, str) or type(value) is int:
        yield value
    else:
        raise ValueError("Invalid grouping key")


def groups(
    snapshot: Snapshot,
    members: tuple[int, ...],
    axis: Axis,
    spatial: SpatialIndex | None,
    limit: int,
    capacity: int,
) -> list[tuple[Bucket, tuple[int, ...]]] | None:
    """Never return a partial set of siblings, even when a budget is exhausted."""
    buckets: dict[Bucket, list[int]] = {}
    for i in members:
        row = snapshot.root[i]
        for key in _memberships(
            axis,
            row[axis.field],
            row[axis.longitude] if axis.longitude else None,
            spatial,
        ):
            limit -= 1
            if limit < 0 or (key not in buckets and len(buckets) >= capacity):
                return None
            buckets.setdefault(key, []).append(i)
    return [
        (key, tuple(buckets[key]))
        for key in sorted(buckets, key=lambda k: (isinstance(k, str), k))
    ]
