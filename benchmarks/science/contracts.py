"""Immutable inputs shared by acquisition, methods and private scorers."""

import csv
import io
import re
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True, slots=True)
class Artifact:
    """One exact, size-bounded, content-addressed public object."""

    key: str
    url: str
    sha256: str
    size: int

    def __post_init__(self) -> None:
        location = urlsplit(self.url)
        if (
            not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,191}", self.key)
            or not re.fullmatch("[0-9a-f]{64}", self.sha256)
            or type(self.size) is not int
            or not 0 < self.size <= 8 * 1024**3
            or location.scheme != "https"
            or not location.hostname
            or location.username is not None
            or location.fragment
        ):
            raise ValueError("Invalid artifact pin")


@dataclass(frozen=True, slots=True)
class Observation:
    """One transport row with opaque, ordered channel aliases and text cells."""

    index: int
    timestamp: str
    values: tuple[tuple[str, str], ...]

    def __post_init__(self) -> None:
        if (
            type(self.index) is not int
            or self.index < 0
            or not self.timestamp
            or len(self.timestamp) > 128
            or not 1 <= len(self.values) <= 4096
            or len(dict(self.values)) != len(self.values)
            or any(
                not re.fullmatch(r"x(?:0|[1-9][0-9]{0,8})", channel)
                or len(cell) > 65536
                or "\0" in cell
                for channel, cell in self.values
            )
        ):
            raise ValueError("Invalid observation")


@dataclass(frozen=True, order=True, slots=True)
class Edge:
    """A directed influence with nonnegative delay in sampling intervals."""

    source: str
    target: str
    lag: int

    def __post_init__(self) -> None:
        if (
            not self.source
            or not self.target
            or type(self.lag) is not int
            or self.lag < 0
        ):
            raise ValueError("Invalid edge")


def csv_bytes(rows: Sequence[Observation]) -> bytes:
    """Serialize a contiguous batch without reordering or coercing cells."""
    if not rows:
        raise ValueError("Empty batch")
    channels = tuple(dict(rows[0].values))
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n", quoting=csv.QUOTE_ALL)
    writer.writerow(("index", "timestamp", *channels))
    for index, row in enumerate(rows, start=rows[0].index):
        if row.index != index or tuple(dict(row.values)) != channels:
            raise ValueError("Inconsistent sequence or channel layout")
        writer.writerow((row.index, row.timestamp, *(v for _, v in row.values)))
    return buffer.getvalue().encode()
