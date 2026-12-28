"""Bounded chronological TGB controls for private, pinned benchmark fixtures."""

from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from struct import Struct
from typing import IO
from zipfile import ZipFile

from eskg.tgb.source import Dataset, Members


@dataclass(frozen=True, slots=True)
class Layout:
    """Original edge, endpoint, instant, relation and node-kind expectations."""

    dataset: Dataset
    events: int
    nodes: int
    instants: int
    relations: int | None
    kinds: int


POLECAT = Layout(Dataset.POLECAT, 1_779_610, 150_931, 1_826, None, 0)
GITHUB = Layout(Dataset.GITHUB, 17_499_577, 5_856_765, 2_510_415, 14, 4)
_RECORD = Struct(">QQQQQ")


@dataclass(frozen=True, slots=True)
class Summary:
    """Internal replay expectations with no endpoint identifiers."""

    splits: tuple[int, int, int]
    thresholds: tuple[int, int]
    relations: dict[int, int]
    boundaries: int
    checkpoints: dict[int, tuple[str, str]]
    prefix_nodes: int


def rows(stream: IO[bytes], width: int) -> Iterator[tuple[int, ...]]:
    """Parse bounded, unsigned, integer-only CSV and check temporal ordering."""
    header = stream.readline(257)
    if len(header) > 256 or len(header.split(b",")) != width:
        raise ValueError("Invalid column count")
    prior = -1
    while raw := stream.readline(257):
        if len(raw) > 256:
            raise ValueError("Excessive TGB row")
        fields = raw.rstrip(b"\r\n").split(b",")
        if len(fields) != width or not all(field.isdigit() for field in fields):
            raise ValueError("Invalid TGB values")
        values = tuple(map(int, fields))
        if max(values) >= 1 << 64:
            raise ValueError("TGB value exceeds unsigned 64-bit range")
        if width == 4 and values[0] < prior:
            raise ValueError("TGB timestamp regression")
        prior = values[0]
        yield values
    if prior == -1:
        raise ValueError("Missing TGB data")


def cuts(
    size: int, copies: int, timestamp: Callable[[int], int]
) -> tuple[int, int]:
    """Compute inclusive integer cutoffs for the loader's linear quantiles.

    Duplicating the sorted times for inverse TKG edges repeats each order
    statistic twice. Integer timestamps admit the floor of each exact cut.
    """
    if size < 1 or copies not in (1, 2):
        raise ValueError("Invalid TGB population")

    def boundary(percent: int) -> int:
        index, fraction = divmod((size * copies - 1) * percent, 100)
        low = timestamp(index // copies)
        high = timestamp((index + 1) // copies) if fraction else low
        return low + (high - low) * fraction // 100

    return boundary(70), boundary(85)


def _check_types(
    archive: ZipFile, members: Members, layout: Layout, nodes: set[int]
) -> None:
    if members.types is None:
        if layout.kinds:
            raise ValueError("Missing type projection")
        return
    kinds: set[int] = set()
    with archive.open(members.types) as data:
        for node, kind in rows(data, 2):
            if node not in nodes:
                raise ValueError("Unknown or duplicate node type")
            nodes.remove(node)
            kinds.add(kind)
            if len(kinds) > layout.kinds:
                raise ValueError("Unexpected node type")
    if nodes or len(kinds) != layout.kinds:
        raise ValueError("Incomplete type projection")


def _splits(
    spool: Path, size: int, copies: int
) -> tuple[tuple[int, int], tuple[int, int, int]]:
    with spool.open("rb") as source:

        def timestamp(index: int) -> int:
            source.seek(index * _RECORD.size)
            data = source.read(8)
            if len(data) != 8:
                raise ValueError("Missing TGB order statistic")
            return int.from_bytes(data, "big")

        def upper(bound: int) -> int:
            low, high = 0, size
            while low < high:
                mid = (low + high) // 2
                if timestamp(mid) <= bound:
                    low = mid + 1
                else:
                    high = mid
            return low

        train, valid = cuts(size, copies, timestamp)
        first, second = upper(train), upper(valid)
        return (train, valid), (first, second - first, size - second)


def capture(
    archive: ZipFile, members: Members, layout: Layout, spool: Path
) -> Summary:
    """Stage ordered facts on private scratch storage and verify public totals.

    The first source endpoint anchors one deterministic historical outgoing
    neighborhood. Retain its ordered digest and the complete prefix digest
    at the order statistics that terminate each chronological split.
    """
    nodes: set[int] = set()
    relations: Counter[int] = Counter()
    count = boundaries = prefix_nodes = 0
    previous = -1
    with archive.open(members.edges) as data, spool.open("xb") as target:
        for count, (time, src, dst, kind) in enumerate(rows(data, 4), start=1):
            boundaries += int(previous != time)
            previous = time
            nodes.update((src, dst))
            if count == 10_000_000:
                prefix_nodes = len(nodes)
            relations[kind] += 1
            if (
                count > layout.events
                or len(nodes) > layout.nodes
                or len(relations) > 4096
            ):
                raise ValueError("Excessive TGB cardinality")
            target.write(_RECORD.pack(time, count, src, dst, kind))
    if (count, len(nodes), boundaries) != (
        layout.events,
        layout.nodes,
        layout.instants,
    ):
        raise ValueError(
            f"TGB cardinality mismatch: {count} {len(nodes)} {boundaries}"
        )
    if layout.relations is not None and len(relations) != layout.relations:
        raise ValueError("Unexpected TGB relation count")
    _check_types(archive, members, layout, nodes)
    copies = 2 if layout.dataset == Dataset.POLECAT else 1
    thresholds, splits = _splits(spool, count, copies)
    first, middle, _ = splits
    checkpoints: dict[int, tuple[str, str]] = {}
    endpoints = {first, first + middle, count}
    complete = sha256()
    sampled = sha256()
    with spool.open("rb") as source:
        anchor = b""
        for index in range(1, count + 1):
            raw = source.read(_RECORD.size)
            if index == 1:
                anchor = raw[16:24]
            complete.update(raw)
            if raw[16:24] == anchor:
                sampled.update(raw)
            if index in endpoints:
                checkpoints[index] = (complete.hexdigest(), sampled.hexdigest())
    return Summary(
        splits,
        thresholds,
        dict(relations),
        boundaries,
        checkpoints,
        prefix_nodes,
    )


def compare(
    archive: ZipFile, members: Members, expected: Summary, spool: Path
) -> int:
    """Reopen the event log and compare every occurrence with source replay.

    Exact row equality by ordinal proves equality of all relation bags for
    every prefix. Check split counts independently by classifying each row.
    """
    complete = sha256()
    sampled = sha256()
    totals: Counter[int] = Counter()
    boundaries = train = validation = test = 0
    previous = anchor = -1
    first, second = expected.thresholds
    start, middle, _ = expected.splits
    if set(expected.checkpoints) != {
        start,
        start + middle,
        sum(expected.splits),
    }:
        raise ValueError("Missing or unexpected TGB split checkpoint")
    with archive.open(members.edges) as data, spool.open("rb") as source:
        data.readline(257)
        index = 0
        while raw := data.readline(257):
            index += 1
            time, src, dst, kind = map(int, raw.split(b","))
            if index == 1:
                anchor = src
            boundaries += int(previous != time)
            previous = time
            if time <= first:
                train += 1
            elif time <= second:
                validation += 1
            else:
                test += 1
            totals[kind] += 1
            record = source.read(_RECORD.size)
            if record != b"".join(
                v.to_bytes(8, "big") for v in (time, index, src, dst, kind)
            ):
                raise ValueError(f"Incorrect TGB occurrence at ordinal {index}")
            complete.update(record)
            if src == anchor:
                sampled.update(record)
            if index in expected.checkpoints:
                if expected.checkpoints[index] != (
                    complete.hexdigest(),
                    sampled.hexdigest(),
                ):
                    raise ValueError("Incorrect TGB historical prefix")
        if source.read(1):
            raise ValueError("Extra TGB occurrence")
    if (
        expected.splits != (train, validation, test)
        or expected.boundaries != boundaries
        or expected.relations != totals
    ):
        raise ValueError("TGB replay mismatch")
    return boundaries
