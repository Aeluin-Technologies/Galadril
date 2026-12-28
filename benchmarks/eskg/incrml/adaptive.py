"""Online image-versus-edit selection for complete keyed snapshots only."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import BinaryIO

from eskg.incrml.measure import Measurement
from eskg.incrml.replay import Change, apply_changes, compare

IMAGE = 1 << 63


@dataclass(frozen=True, slots=True)
class Decision:
    """An image replaces all active keys at this version without removing history."""

    image: bool
    edits: tuple[Change, ...]


@dataclass(frozen=True, slots=True)
class Adaptive:
    """Publish includes selection. Restore separately decodes the retained journal."""

    image: bool
    select_wall_ns: int
    select_cpu_ns: int
    publish: Measurement
    restore: Measurement


def choose(
    prior: Mapping[bytes, bytes] | None, current: Mapping[bytes, bytes]
) -> Decision:
    """Use only the last committed and current complete sources.

    Each frame has a common 12-byte header. An initial image is mandatory.
    A nonempty-to-empty transition requires only a new image header.
    Prefer deltas on later ties.
    """
    if prior is not None:
        if not current:
            return Decision(bool(prior), ())
        edits = compare(prior, current)
        if not edits:
            return Decision(False, ())
        delta_size = sum(
            7
            + len(edit.key)
            + (4 + len(edit.before) if edit.before is not None else 0)
            + (4 + len(edit.after) if edit.after is not None else 0)
            for edit in edits
        )
        image_size = sum(
            11 + len(key) + len(value) for key, value in current.items()
        )
        if delta_size <= image_size:
            return Decision(False, edits)
    return Decision(
        True,
        tuple(
            Change(key, None, value) for key, value in sorted(current.items())
        ),
    )


def _take(stream: BinaryIO, size: int) -> bytes:
    data = stream.read(size)
    if len(data) != size:
        raise ValueError("Truncated adaptive journal")
    return data


def _field(stream: BinaryIO) -> bytes | None:
    flag = _take(stream, 1)
    if flag == b"\x00":
        return None
    if flag != b"\x01":
        raise ValueError("Invalid presence field")
    size = int.from_bytes(_take(stream, 4), "big")
    if size > 128 << 20:
        raise ValueError("Oversized observation")
    return _take(stream, size)


def restore(
    stream: BinaryIO,
    version: int,
    prior: dict[bytes, bytes],
    *,
    raw_image: bool | None = None,
) -> dict[bytes, bytes]:
    """Recover one durable prefix, rejecting malformed or stale predecessors."""
    initial = stream.tell() == 0
    position = int.from_bytes(_take(stream, 4), "big")
    descriptor = int.from_bytes(_take(stream, 8), "big")
    tagged = bool(descriptor & IMAGE)
    if tagged and raw_image is not None:
        raise ValueError("Unexpected tag in fixed-policy journal")
    image = tagged if raw_image is None else raw_image
    count = descriptor & (IMAGE - 1)
    if (
        position != version
        or (initial and raw_image is None and not image)
        or count > 10_000_000
    ):
        raise ValueError("Invalid adaptive frame")
    state: dict[bytes, bytes] = {} if image else prior
    previous = b""
    changes: list[Change] = []
    for _ in range(count):
        key = _field(stream)
        before = _field(stream)
        after = _field(stream)
        if not key or key <= previous:
            raise ValueError("Invalid adaptive key order")
        previous = key
        if image:
            if before is not None or after is None:
                raise ValueError("Invalid image record")
            state[key] = after
        else:
            changes.append(Change(key, before, after))
    if not image:
        apply_changes(state, changes)
    return state
