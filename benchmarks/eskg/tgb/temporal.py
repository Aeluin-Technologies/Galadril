"""A chronological occurrence spool, outgoing postings and isolated revision log."""

import sqlite3
from array import array
from collections.abc import Generator, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import batched
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

Records = NDArray[np.uint64]
Event = tuple[int, int, int, int, int]
CUTS = (5, 8, 12, 16, 20)


def words(values: Records | NDArray[np.int64]) -> list[int]:
    """Decode unsigned record words and nonnegative NumPy count vectors."""
    if values.dtype.kind == "i" and np.any(values < 0):
        raise ValueError("Unexpected negative value")
    native = array("Q")
    native.frombytes(values.astype(np.uint64, copy=False).tobytes())
    return native.tolist()


def _integers(rows: Iterable[tuple[object, ...]]) -> Iterator[tuple[int, ...]]:
    for row in rows:
        parsed: list[int] = []
        for value in row:
            if not isinstance(value, int):
                raise ValueError("Expected SQLite integer")
            parsed.append(value)
        yield tuple(parsed)


@dataclass(frozen=True)
class Probe:
    """Inclusive valid-time interval for a source and optional relation union."""

    source: int
    low: int
    high: int
    relations: tuple[int, ...]


@dataclass(frozen=True)
class Index:
    """Private array index of original ordinals. No materialized inverse facts."""

    records: Records
    offsets: NDArray[np.int32]
    heads: NDArray[np.uint64]

    @classmethod
    def build(cls, records: Records, folder: Path) -> "Index":
        """Persist only one 32-bit offset per occurrence in source/ordinal order."""
        if (
            records.ndim != 2
            or records.shape[1] != 5
            or not 1 <= len(records) <= 20_000_000
        ):
            raise ValueError("Invalid temporal index budget")
        order = np.argsort(records[:, 2], kind="stable").astype("<i4")
        with (folder / "outgoing").open("xb") as target:
            order.tofile(target)
        return cls.open(records, folder)

    @classmethod
    def open(cls, records: Records, folder: Path) -> "Index":
        """Verify ordinal coverage and strict ordering before indexed reads."""
        path = folder / "outgoing"
        if path.stat().st_size != 4 * len(records):
            raise ValueError("Incomplete posting file")
        offsets = np.fromfile(path, dtype="<i4").view(np.int32)
        if offsets.min() < 0 or offsets.max() >= len(records):
            raise ValueError("Foreign posting")
        heads = np.take(records[:, 2], offsets).astype(np.uint64, copy=False)
        if np.any(heads[1:] < heads[:-1]) or np.any(
            np.logical_and(
                np.equal(heads[1:], heads[:-1]), offsets[1:] <= offsets[:-1]
            )
        ):
            raise ValueError("Duplicate or unordered postings")
        return cls(records, offsets, heads)

    def postings(self, source: int) -> NDArray[np.int32]:
        """Resolve one outgoing key without scanning unrelated observations."""
        if source < 0:
            return self.offsets[:0]
        key = np.uint64(source)
        first = np.searchsorted(self.heads, key)
        last = np.searchsorted(self.heads, key, side="right")
        return self.offsets[first:last]


@dataclass(frozen=True)
class Change:
    """Simulated availability tick and immutable occurrence replacement."""

    known: int
    row: Event
    deleted: bool = False


def changes(records: Records, offsets: list[int]) -> list[list[Change]]:
    """Create fresh occurrences, withdraw originals, restore and correct them."""
    batches: list[list[Change]] = [[], [], [], []]
    for i, offset in enumerate(offsets, 1):
        instant, order, src, dst, kind = words(records[offset : offset + 1])
        fresh = (instant, len(records) + i, src, dst, kind)
        original = (instant, order, src, dst, kind)
        batches[0].append(Change(8, fresh))
        batches[1].append(Change(12, original, True))
        batches[2].append(Change(16, original))
        batches[3].append(Change(20, (instant - 1, order, src, dst, kind)))
    return batches


@contextmanager
def connect(folder: Path) -> Generator[sqlite3.Connection]:
    """Use a private on-worker log with one atomic commit per synthetic batch."""
    db = sqlite3.connect(folder / "overlay.sqlite", timeout=5)
    try:
        db.execute("PRAGMA synchronous=FULL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS batches(
                known INTEGER PRIMARY KEY, size INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS edits(
                known INTEGER NOT NULL, recorded INTEGER NOT NULL, observed INTEGER NOT NULL,
                instant INTEGER NOT NULL, ordinal INTEGER NOT NULL, source INTEGER NOT NULL,
                destination INTEGER NOT NULL, relation INTEGER NOT NULL, deleted INTEGER NOT NULL,
                PRIMARY KEY (known, ordinal), CHECK(observed<=recorded AND recorded<known));
            CREATE INDEX IF NOT EXISTS by_source ON edits(source, ordinal, known DESC);
        """)
        yield db
    finally:
        db.close()


def apply(db: sqlite3.Connection, batch: list[Change]) -> None:
    """Append one complete, contiguous, nonempty fixture batch or refuse it."""
    if not 1 <= len(batch) <= 1024 or len(
        {item.row[1] for item in batch}
    ) != len(batch):
        raise ValueError("Invalid edit batch")
    with db:
        history = list(
            _integers(
                db.execute("SELECT known,size FROM batches ORDER BY known")
            )
        )
        step = len(history) + 1
        if step >= len(CUTS) or any(
            row != (cut, len(batch))
            for row, cut in zip(history, CUTS[1:step], strict=True)
        ):
            raise ValueError("Invalid predecessor")
        known = CUTS[step]
        if any(item.known != known for item in batch):
            raise ValueError("Discontinuous publication")
        db.execute("INSERT INTO batches VALUES(?,?)", (known, len(batch)))
        db.executemany(
            "INSERT INTO edits VALUES(?,?,?,?,?,?,?,?,?)",
            (
                (
                    known,
                    known - 1,
                    1 if known == 20 else known - 2,
                    *item.row,
                    item.deleted,
                )
                for item in batch
            ),
        )


def retrieve(
    index: Index, db: sqlite3.Connection, probe: Probe, known: int
) -> list[Event]:
    """Resolve the latest revision first, preserving occurrence multiplicity."""
    heads: dict[int, Event | None] = {}
    for instant, order, src, dst, kind, deleted in _integers(
        db.execute(
            """SELECT instant,ordinal,source,destination,relation,deleted
           FROM edits WHERE source=? AND known<=? ORDER BY ordinal,known DESC""",
            (probe.source, known),
        )
    ):
        heads.setdefault(
            order, None if deleted else (instant, order, src, dst, kind)
        )
    result: list[Event] = []
    if known >= CUTS[0]:
        rows = np.take(index.records, index.postings(probe.source), axis=0)
        for instant, order, src, dst, kind in batched(
            words(rows), 5, strict=True
        ):
            if (
                order not in heads
                and probe.low <= instant <= probe.high
                and (not probe.relations or kind in probe.relations)
            ):
                result.append((instant, order, src, dst, kind))
    for head in heads.values():
        if (
            head
            and probe.low <= head[0] <= probe.high
            and (not probe.relations or head[4] in probe.relations)
        ):
            result.append(head)
    return sorted(result)
