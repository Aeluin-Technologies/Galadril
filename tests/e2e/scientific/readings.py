"""Reconcile observer projections without relying on database row ordering."""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from science.transport import Chunk


@dataclass(frozen=True, slots=True)
class Reading:
    """One graph observation with a tenant-local LI-ESKG binding."""

    index: int
    coordinate: str
    event: str
    entity: str
    identity: str
    values: Mapping[str, object] = field(repr=False)


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (str, float, int)):
        raise AssertionError("Invalid scalar evidence")
    try:
        result = float(value)
    except (ValueError, OverflowError):
        raise AssertionError("Invalid scalar evidence") from None
    if not math.isfinite(result):
        raise AssertionError("Non-finite scalar evidence")
    return result


def reconcile(chunk: Chunk, readings: Sequence[Reading]) -> tuple[Reading, ...]:
    """Require a bijection of submitted rows and persisted events.

    The observer retains finite numeric channels separately from the original
    CSV. Non-numeric cells are not interpreted as missing numbers.
    """
    ordered = tuple(sorted(readings, key=lambda row: row.index))
    if len(ordered) != len(chunk.rows) or len(
        {r.event for r in ordered}
    ) != len(ordered):
        raise AssertionError("Missing or repeated graph observation")
    bindings: dict[str, str] = {}
    for sample, row in zip(chunk.rows, ordered, strict=True):
        if (sample.index, sample.timestamp) != (row.index, row.coordinate):
            raise AssertionError("Unexpected measurement coordinate")
        if bindings.setdefault(row.entity, row.identity) != row.identity:
            raise AssertionError("Conflicting LI-ESKG bindings")
        expected: dict[str, float] = {}
        for channel, cell in sample.values:
            try:
                expected[channel] = float(cell)
            except ValueError:
                continue
        if expected != {
            key: _number(value) for key, value in row.values.items()
        }:
            raise AssertionError("Unexpected scientific scalar evidence")
    if len(set(bindings.values())) != len(bindings):
        raise AssertionError("LI-ESKG identity linked to multiple subjects")
    return ordered
