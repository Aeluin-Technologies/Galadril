"""Simulated revision controls over one original occurrence, never source labels."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Stamp:
    """Synthetic observation, recording and availability ticks."""

    observed: int
    recorded: int
    known: int


@dataclass(frozen=True, slots=True)
class Revision:
    """A synthetic replacement with one real ordinal and a valid-time point."""

    ordinal: int
    sequence: int
    valid: int
    stamp: Stamp
    deleted: bool = False


def control(ordinal: int, timestamp: int) -> tuple[Revision, ...]:
    """Build a reproducible withdrawal, reinsert and retroactive correction."""
    return (
        Revision(ordinal, 1, timestamp, Stamp(3, 4, 5)),
        Revision(ordinal, 2, timestamp, Stamp(7, 8, 9), deleted=True),
        Revision(ordinal, 3, timestamp, Stamp(10, 11, 12)),
        Revision(ordinal, 4, timestamp - 1, Stamp(1, 14, 15)),
    )


def select(
    history: tuple[Revision, ...], valid: int, known: int
) -> Revision | None:
    """Choose the available replacement before applying the valid-time filter.

    Raises:
        ValueError: Incomplete, ambiguous or non-causal synthetic history.
    """
    if not history:
        raise ValueError("Missing original occurrence")
    selected = None
    prior = 0
    for sequence, item in enumerate(history, start=1):
        clock = item.stamp
        if (
            item.ordinal < 1
            or item.ordinal != history[0].ordinal
            or item.sequence != sequence
            or not 0 <= clock.observed <= clock.recorded <= clock.known
            or clock.recorded <= prior
        ):
            raise ValueError("Invalid synthetic history")
        prior = clock.known
        if prior <= known:
            selected = item
    if selected is None or selected.deleted or selected.valid != valid:
        return None
    return selected
