"""Exact change controls for keyed source snapshots."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Change:
    """Compare-and-set one source key. None denotes absence."""

    key: bytes
    before: bytes | None
    after: bytes | None


def ordered(versions: Sequence[int], count: int) -> tuple[int, ...]:
    """Require every release position exactly once in chronological order."""
    if count < 1 or len(versions) != count:
        raise ValueError("Incomplete history")
    first = versions[0]
    if first not in (0, 1) or any(
        version != index for index, version in enumerate(versions, first)
    ):
        raise ValueError("Invalid version sequence")
    return tuple(versions)


def compare(
    previous: Mapping[bytes, bytes], current: Mapping[bytes, bytes]
) -> tuple[Change, ...]:
    """Detect implicit changes without inspecting a subsequent version."""
    return tuple(
        Change(key, previous.get(key), current.get(key))
        for key in sorted(previous.keys() | current.keys())
        if previous.get(key) != current.get(key)
    )


def apply_changes(state: dict[bytes, bytes], changes: Sequence[Change]) -> None:
    """Check all explicit predecessors and unique keys before applying a batch."""
    seen: set[bytes] = set()
    for change in changes:
        if (
            not change.key
            or change.key in seen
            or state.get(change.key) != change.before
            or change.before == change.after
        ):
            raise ValueError("Stale or ambiguous source delta")
        seen.add(change.key)
    for change in changes:
        if change.after is None:
            del state[change.key]
        else:
            state[change.key] = change.after
