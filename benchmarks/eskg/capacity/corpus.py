"""Frozen chronological GitHub prefix and separate deterministic smoke data."""

import os
from array import array
from collections.abc import Iterator
from functools import cached_property
from itertools import batched, islice
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from eskg.download import fetch
from eskg.tgb.replay import GITHUB, rows
from eskg.tgb.source import Dataset, header, inspect_archive
from numpy.typing import NDArray

Matrix = NDArray[np.int64]
SIZE = 10_000_000
ENTITIES = 3_690_620
DIGEST = "ddf6b00b011782df1dbe1285e310664aa457e03ff9ee57dd770ec3c14eb39e69"
BYTES = 589_665_629


def integers(values: Matrix) -> list[int]:
    """Decode a signed NumPy integer vector using native byte order."""
    if values.dtype.kind != "i" or values.dtype.itemsize != 8:
        raise ValueError("Invalid signed vector")
    native = array("q")
    native.frombytes(values.astype(np.int64, copy=False).tobytes())
    return native.tolist()


def tuples(values: Matrix, width: int) -> Iterator[tuple[int, ...]]:
    """Read bounded typed batches without erasing column or row boundaries."""
    if values.ndim != 2 or values.shape[1] != width or width < 1:
        raise ValueError("Unexpected matrix shape")
    for start in range(0, len(values), 50000):
        words = iter(integers(values[start : start + 50000]))
        yield from batched(words, width, strict=True)


class Population:
    """Numeric source rows and independent occurrence indices in original order."""

    def __init__(self, events: Matrix, nodes: Matrix) -> None:
        self.events = events
        self.nodes = nodes

    def check(self, size: int, endpoints: int) -> None:
        """Reject wrong counts, ordering, negative values and missing types."""
        if self.events.shape != (size, 4) or self.nodes.shape != (endpoints, 2):
            raise ValueError("Wrong population cardinality")
        if (
            np.any(self.events < 0)
            or np.any(self.nodes < 0)
            or np.any(np.diff(self.events[:, 0]) < 0)
        ):
            raise ValueError("Invalid source ordering or value")
        if not np.array_equal(np.unique(self.events[:, 1:3]), self.nodes[:, 0]):
            raise ValueError("Inconsistent endpoint set")

    @cached_property
    def outgoing(self) -> Matrix:
        """Stable order of source occurrence offsets by head."""
        return np.argsort(self.events[:, 1], kind="stable")

    @cached_property
    def outgoing_pairs(self) -> Matrix:
        """Independent big-endian ordinal and destination bytes for every posting."""
        pairs = np.empty((len(self.events), 2), dtype=">i8")
        pairs[:, 0] = self.outgoing + 1
        pairs[:, 1] = self.events[self.outgoing, 2]
        return pairs

    @cached_property
    def incoming(self) -> Matrix:
        """Stable order of source occurrence offsets by tail."""
        return np.argsort(self.events[:, 2], kind="stable")

    @cached_property
    def degrees(self) -> Matrix:
        """Out, in, and total incidence counts per endpoint."""
        keys = self.nodes[:, 0]
        counts: list[Matrix] = []
        for field in (1, 2):
            ids, freq = np.unique(self.events[:, field], return_counts=True)
            column = np.zeros(len(keys), dtype=np.int64)
            column[np.searchsorted(keys, ids)] = freq
            counts.append(column)
        return np.column_stack((counts[0], counts[1], counts[0] + counts[1]))

    def incident(self, key: int, outgoing: bool) -> Matrix:
        """Return source offsets for one endpoint direction."""
        order = self.outgoing if outgoing else self.incoming
        column = self.events[:, 1 if outgoing else 2]
        low = int(np.searchsorted(column, key, sorter=order))
        high = int(np.searchsorted(column, key + 1, sorter=order))
        return order[low:high]


def acquire() -> Path:
    """Pin the exact first-capture ZIP in the caller's private scratch area."""
    path = Path(os.environ["TEST_TMPDIR"]) / "capacity-github.zip"
    fetch(Dataset.GITHUB.url, path, max_bytes=BYTES, size=BYTES, sha256=DIGEST)
    return path


def _read(records: Iterator[tuple[int, ...]], count: int, width: int) -> Matrix:
    data = np.fromiter(records, dtype=np.dtype((np.int64, width)), count=count)
    if next(records, None) is not None:
        raise ValueError("Unexpected trailing records")
    return data.view(np.int64)


def github(path: Path) -> Population:
    """Select the frozen prefix, then read all authorized node types."""
    with ZipFile(path) as archive:
        members = inspect_archive(archive, Dataset.GITHUB)
        if (
            members.types is None
            or header(archive, members.edges)
            != "timestamp,head,tail,relation_type"
            or header(archive, members.types) != "node_id,type"
        ):
            raise ValueError("Unexpected GitHub schema")
        with archive.open(members.edges) as source:
            events = _read(islice(rows(source, 4), SIZE), SIZE, 4)
        with archive.open(members.types) as source:
            nodes = _read(rows(source, 2), GITHUB.nodes, 2)
    nodes = nodes[np.argsort(nodes[:, 0])]
    if (
        np.any(np.diff(nodes[:, 0]) <= 0)
        or np.unique(nodes[:, 1]).size != GITHUB.kinds
    ):
        raise ValueError("Invalid node type registry")
    keys = np.unique(events[:, 1:3])
    data = Population(events, nodes[np.searchsorted(nodes[:, 0], keys)])
    data.check(SIZE, ENTITIES)
    return data


def fixture() -> Population:
    """Exercise all query shapes with a small deterministic source double."""
    index = np.arange(10_000, dtype=np.int64)
    keys = np.arange(1_000, dtype=np.int64)
    events = np.column_stack(
        (index // 2, index % 1000, (index * 7 + 1) % 1000, index % 14)
    )
    data = Population(events, np.column_stack((keys, keys % 4)))
    data.check(10_000, 1_000)
    return data
