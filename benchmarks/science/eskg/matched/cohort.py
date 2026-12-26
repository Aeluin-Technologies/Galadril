"""Private grader adapter for the pinned cleaned S release. No worker imports."""

import mmap
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from measure import History
from private_source import binding

SIZE = 277383467
DIGEST = "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"


@dataclass(frozen=True, slots=True, repr=False)
class Span:
    """Bounded private byte range in a previously verified release."""

    start: int
    end: int


def positions(data: mmap.mmap) -> tuple[Span, ...]:
    """Verify exact array framing without materializing histories."""
    if data[:1] != b"[":
        raise ValueError("Invalid history container")
    cursor = 1
    offsets: list[Span] = []
    for i in range(500):
        if data[cursor : cursor + 6] != b"\n    {":
            raise ValueError("Invalid history prefix")
        start = cursor + 5
        end = data.find(b"\n    }", start, min(start + (16 << 20), len(data)))
        if end == -1:
            raise ValueError("Invalid history size")
        cursor = end + 6
        offsets.append(Span(start, cursor))
        if i < 499:
            if data[cursor : cursor + 1] != b",":
                raise ValueError("Invalid history separator")
            cursor += 1
    if len(data) - cursor > 3 or data[cursor:] not in (b"\n]", b"\n]\n"):
        raise ValueError("Invalid history suffix")
    return tuple(offsets)


def load(data: mmap.mmap, span: Span) -> History:
    """Parse one row privately and suppress all data-dependent diagnostics."""
    if (
        not 0 <= span.start < span.end <= len(data)
        or span.end - span.start > 16 << 20
    ):
        raise ValueError("Invalid span")
    try:
        row = History.model_validate_json(data[span.start : span.end])
    except ValueError:
        raise ValueError("Invalid source schema") from None
    if (
        not len(row.haystack_sessions)
        == len(row.haystack_dates)
        == len(row.haystack_session_ids)
    ):
        raise ValueError("Invalid alignment")
    return row


@dataclass(frozen=True, slots=True, repr=False)
class Release:
    """Grader-only capability. Only alias and identity are passed to Launch."""

    alias: Path
    identity: tuple[int, int]
    data: mmap.mmap
    spans: tuple[Span, ...]


@contextmanager
def authenticated(path: Path) -> Iterator[Release]:
    """Any result stays quarantined until the final digest check succeeds."""
    source = path.lstat()
    with binding(path, SIZE, DIGEST) as (alias, data):
        info = alias.lstat()
        if (info.st_dev, info.st_ino) != (source.st_dev, source.st_ino):
            raise ValueError("Changed source identity")
        yield Release(
            alias, (source.st_dev, source.st_ino), data, positions(data)
        )
