"""Private, pinned component split and aligned paired river histories."""

import csv
from collections import deque
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import file_digest, sha256
from io import TextIOWrapper
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from science.rivers.graph import REGIONS, Graph, graph, groups
from science.rivers.projection import Station, project, stations

_RELEASE = "4f779fa9222653af092046eacba39a955cc65638bfb70fb7e31a32d9d8373b55"
_YEAR = {"bav": 2019, "east": 2021}
_STEP = timedelta(minutes=15)
_LENGTH = 672
type Edge = tuple[int, int]
type Sample = tuple[float, float]
type Window = tuple[Sample, ...]


@dataclass(frozen=True, slots=True, repr=False)
class Pair:
    """Private aliases, dense component ordinal and first-to-second indicator."""

    nodes: Edge
    block: int
    truth: int


def _components(edges: Graph) -> dict[int, int]:
    neighbors = {node: set(values) for node, values in edges.items()}
    for node, values in edges.items():
        linked = neighbors[node]
        if len(set(values)) != len(values) or not linked.issubset(edges):
            raise ValueError("Invalid transfer adjacency")
        for other in values:
            neighbors[other].add(node)
    roots: dict[int, int] = {}
    for first in sorted(edges):
        if first in roots:
            continue
        pending = [first]
        roots[first] = first
        while pending:
            for other in neighbors[pending.pop()]:
                if other not in roots:
                    roots[other] = first
                    pending.append(other)
    return roots


def _priority(edge: Edge) -> tuple[bytes, Edge]:
    a, b = edge
    return sha256(f"transfer-v1:{a},{b}".encode("ascii")).digest(), edge


def _alias(node: int) -> tuple[bytes, int]:
    return sha256(f"transfer-alias-v1:{node}".encode("ascii")).digest(), node


def select(edges: Graph, excluded: set[int]) -> tuple[Pair, ...]:
    """Exclude entire weak components before globally greedy station matching.

    Loops and reciprocal edges may connect a block but never supply a label.
    Component numbers follow the smallest station in each retained component.

    Raises:
        ValueError: Repeated arc or missing station.
    """
    roots = _components(edges)
    blocked = {roots[node] for node in excluded if node in roots}
    candidates = (
        (min(a, b), max(a, b))
        for a, values in edges.items()
        if roots[a] not in blocked
        for b in values
        if a != b and a not in edges[b]
    )
    used: set[int] = set()
    chosen: list[Edge] = []
    for edge in sorted(candidates, key=_priority):
        if used.isdisjoint(edge):
            a, b = sorted(edge, key=_alias)
            chosen.append((a, b))
            used.update(edge)
    retained = sorted({roots[a] for a, _ in chosen})
    blocks = {root: i for i, root in enumerate(retained)}
    return tuple(
        Pair((a, b), blocks[roots[a]], int(b in edges[a])) for a, b in chosen
    )


def shared(east: dict[int, Station], previous: Iterable[Station]) -> set[int]:
    """Match exact provider-scoped IDs or exact released coordinate pairs."""
    identities: set[tuple[str, str]] = set()
    coordinates: set[Sample] = set()
    for station in previous:
        identities.add((station.origin, station.original_id))
        coordinates.add((station.x, station.y))
    return {
        node
        for node, station in east.items()
        if (station.origin, station.original_id) in identities
        or (station.x, station.y) in coordinates
    }


def _metadata(source: Path, region: str, edges: Graph) -> dict[int, Station]:
    with ZipFile(source) as archive:
        info = archive.getinfo(f"product/rivers_meta_{REGIONS[region]}.csv")
        if info.file_size > 1_048_576:
            raise ValueError("Oversized metadata")
        entries = stations(archive.read(info).decode("utf-8").splitlines())
    if entries.keys() != edges.keys():
        raise ValueError("Invalid station domain")
    return entries


def _exclude(source: Path, edges: Graph) -> set[int]:
    east = _metadata(source, "east", edges)
    triples = groups(edges, "random_3")
    excluded = {59, 176, 257}
    excluded.update(triples[0])
    excluded.update(triples[68])
    excluded.update(groups(edges, "confounder_3")[0])
    for region in ("bav", "flood"):
        previous = _metadata(source, region, graph(source, region))
        excluded.update(shared(east, previous.values()))
    return excluded


def roster(source: Path, region: str) -> tuple[Pair, ...]:
    """Freeze pairs without accessing the series or assessing availability.

    Raises:
        ValueError: Invalid archive, geography, adjacency or unsupported cut.
    """
    if region not in _YEAR:
        raise ValueError("Unsupported transfer region")
    try:
        with source.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != _RELEASE:
                raise ValueError("Invalid archive")
        edges = graph(source, region)
        excluded: set[int] = set()
        if region == "east":
            excluded = _exclude(source, edges)
        else:
            _ = _metadata(source, region, edges)
        return select(edges, excluded)
    except (OSError, KeyError, IndexError, ValueError, BadZipFile, csv.Error):
        raise ValueError("Invalid transfer release") from None


def _quarter(lines: Iterator[str], year: int, history: bool) -> Iterator[str]:
    start = datetime(year, 4, 1) if history else datetime(year + 1, 1, 1)
    end = datetime(year, 7, 1) if history else datetime(year + 1, 4, 1)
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
            raise ValueError("Invalid native grid")
        previous = instant
        if start <= instant < end:
            yield line


class _Run:
    """Keep the last complete week even when the final run is shorter."""

    def __init__(self) -> None:
        self.current: deque[Sample] = deque(maxlen=_LENGTH)
        self.last: Window = ()

    def close(self) -> None:
        """Save a complete suffix and reset on any gap."""
        if len(self.current) == _LENGTH:
            self.last = tuple(self.current)
        self.current.clear()

    def add(self, first: str, second: str) -> None:
        """Require complete observations for both aliases at the same tick."""
        if first and second:
            self.current.append((float(first), float(second)))
        else:
            self.close()


def extract(
    lines: Iterator[str], region: str, pairs: tuple[Pair, ...], *, history: bool
) -> tuple[Window, ...]:
    """Project the fixed native quarter, retaining empty windows in place.

    Raises:
        ValueError: Invalid grid, header, selected cell or region.
    """
    if not pairs:
        return ()
    runs = tuple(_Run() for _ in pairs)
    nodes = tuple(node for pair in pairs for node in pair.nodes)
    previous: datetime | None = None
    try:
        for record in project(_quarter(lines, _YEAR[region], history), nodes):
            instant = datetime.fromisoformat(record.timestamp)
            if previous is not None and instant - previous != _STEP:
                for run in runs:
                    run.close()
            previous = instant
            cells = record.values
            for i, run in enumerate(runs):
                run.add(cells[2 * i][1], cells[2 * i + 1][1])
    except (KeyError, ValueError, IndexError, csv.Error, OverflowError):
        raise ValueError("Invalid transfer series") from None
    for run in runs:
        run.close()
    return tuple(run.last for run in runs)


def _verify(source: Path, region: str, pairs: tuple[Pair, ...]) -> None:
    if pairs != roster(source, region):
        raise ValueError("Transfer roster mismatch")


def windows(
    source: Path, region: str, roster: tuple[Pair, ...], *, history: bool
) -> tuple[Window, ...]:
    """Recheck pins and frozen membership before reading one approved series.

    Raises:
        ValueError: Unverified roster, invalid stream or oversized series.
    """
    _verify(source, region, roster)
    if not roster:
        return ()
    try:
        with ZipFile(source) as archive:
            info = archive.getinfo(f"product/rivers_ts_{REGIONS[region]}.csv")
            if info.file_size > 620_000_000:
                raise ValueError("Oversized river series")
            with (
                archive.open(info) as member,
                TextIOWrapper(member, encoding="utf-8", newline="") as stream,
            ):
                return extract(stream, region, roster, history=history)
    except (OSError, BadZipFile, KeyError):
        raise ValueError("Invalid transfer archive") from None
