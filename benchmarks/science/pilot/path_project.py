"""Private projection of quarter-hour histories, with no labels or source IDs."""

import csv
import json
import sys
from collections import deque
from collections.abc import Iterator
from datetime import datetime, timedelta
from io import TextIOWrapper
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from science.pilot.network import pinned_panels
from science.rivers.graph import Nodes
from science.rivers.projection import project

type Row = tuple[float, ...]
type Window = tuple[Row, ...]

_START = datetime(2023, 10, 1)
_END = datetime(2024, 1, 1)
_STEP = timedelta(minutes=15)
_LENGTH = 672


def _quarter(lines: Iterator[str]) -> Iterator[str]:
    """Screen the native clock before decoding selected cells with project."""
    yield next(lines, "")
    previous: datetime | None = None
    for line in lines:
        stamp = next(csv.reader([line.partition(",")[0]], strict=True))
        instant = datetime.fromisoformat(stamp[0])
        if (
            instant.tzinfo is not None
            or instant.minute % 15
            or instant.second
            or instant.microsecond
            or (previous is not None and instant <= previous)
        ):
            raise ValueError("Invalid river grid")
        previous = instant
        if _START <= instant < _END:
            yield line


class _History:
    """Retain the last full week even if a shorter run follows."""

    def __init__(self) -> None:
        self.current: deque[Row] = deque(maxlen=_LENGTH)
        self.last: Window = ()

    def close(self) -> None:
        """End this run without padding or bridging a missing tick."""
        if len(self.current) == _LENGTH:
            self.last = tuple(self.current)
        self.current.clear()

    def add(self, cells: tuple[str, ...]) -> None:
        """Require simultaneous observations from all four aliases."""
        if "" in cells:
            self.close()
        else:
            self.current.append(tuple(map(float, cells)))


def windows(
    lines: Iterator[str], roster: tuple[Nodes, ...]
) -> tuple[Window, ...]:
    """Project once in alias order and keep empty windows at their ordinals.

    Raises:
        ValueError: Invalid header, grid, dimensions or selected measurements.
    """
    if not roster or any(len(nodes) != 4 for nodes in roster):
        raise ValueError("Invalid panel width")
    nodes = tuple(node for panel in roster for node in panel)
    runs = tuple(_History() for _ in roster)
    previous: datetime | None = None
    try:
        for record in project(_quarter(lines), nodes):
            instant = datetime.fromisoformat(record.timestamp)
            if previous is not None and instant - previous != _STEP:
                for run in runs:
                    run.close()
            previous = instant
            cells = tuple(value for _, value in record.values)
            for i, run in enumerate(runs):
                run.add(cells[4 * i : 4 * i + 4])
    except (ValueError, IndexError, csv.Error, OverflowError):
        raise ValueError("Invalid river series") from None
    for run in runs:
        run.close()
    return tuple(run.last for run in runs)


def encode(index: int, rows: Window) -> str:
    """Emit only ordinal and finite floats or the empty availability marker."""
    return json.dumps(
        {"index": index, "rows": rows}, separators=(",", ":"), allow_nan=False
    )


def main() -> None:
    """Verify the release before opening the single approved series member."""
    source = Path(sys.argv[1])
    _, roster = pinned_panels(source)
    try:
        with ZipFile(source) as archive:
            info = archive.getinfo("product/rivers_ts_bavaria.csv")
            if info.file_size > 620_000_000:
                raise ValueError("Oversized river series")
            with (
                archive.open(info) as member,
                TextIOWrapper(member, encoding="utf-8", newline="") as stream,
            ):
                batches = windows(stream, roster)
    except (OSError, KeyError, BadZipFile):
        raise ValueError("Invalid river archive") from None
    for index, rows in enumerate(batches):
        print(encode(index, rows))


if __name__ == "__main__":
    main()
