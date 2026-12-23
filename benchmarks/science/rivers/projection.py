"""Role-separated views of the immutable river archive."""

import csv
import math
import re
from collections.abc import Iterable, Iterator
from datetime import datetime
from io import TextIOWrapper
from pathlib import Path
from zipfile import ZipFile

from pydantic import BaseModel, ConfigDict, Field

from science.contracts import Observation
from science.rivers.graph import REGIONS, Graph, Nodes, graph, groups


def _resolve(source: Path, selection: str) -> tuple[str, Graph, Nodes]:
    match = re.fullmatch(
        r"(east|bav|flood):([a-z_]+_[35]):(0|[1-9][0-9]{0,4})", selection
    )
    if not match:
        raise ValueError("Invalid river selection")
    region, protocol, ordinal = match.groups()
    edges = graph(source, region)
    samples = groups(edges, protocol)
    if int(ordinal) >= len(samples):
        raise ValueError("Unknown subgraph")
    return REGIONS[region], edges, samples[int(ordinal)]


def project(lines: Iterator[str], nodes: Nodes) -> Iterator[Observation]:
    """Preserve station cells including gaps, retaining ascending node order."""
    rows = csv.reader(lines, strict=True)
    header = next(rows, list[str]())
    if not header or header[0] != "datetime" or len(set(header)) != len(header):
        raise ValueError("Invalid river header")
    indices = tuple(header.index(str(n)) for n in nodes)
    previous: datetime | None = None
    for i, row in enumerate(rows):
        if len(row) != len(header):
            raise ValueError("Ragged river row")
        instant = datetime.fromisoformat(row[0])
        if previous is not None and instant <= previous:
            raise ValueError("River series out of order")
        previous = instant
        values = tuple((f"x{j}", row[col]) for j, col in enumerate(indices))
        if any(cell and not math.isfinite(float(cell)) for _, cell in values):
            raise ValueError("Nonfinite discharge")
        yield Observation(index=i, timestamp=row[0], values=values)


def observations(source: Path, selection: str) -> Iterator[Observation]:
    """Yield the graph-blind transport view of a verified archive."""
    region, _, nodes = _resolve(source, selection)
    with ZipFile(source) as archive:
        info = archive.getinfo(f"product/rivers_ts_{region}.csv")
        if info.file_size > 620_000_000:
            raise ValueError("Oversized river series")
        with (
            archive.open(info) as member,
            TextIOWrapper(member, encoding="utf-8", newline="") as text,
        ):
            yield from project(text, nodes)


def labels(source: Path, selection: str) -> tuple[tuple[int, ...], ...]:
    """Return private upstream labels in effect-by-cause order."""
    _, edges, nodes = _resolve(source, selection)
    return tuple(
        tuple(int(effect in edges[cause]) for cause in nodes)
        for effect in nodes
    )


class Station(BaseModel):
    """Private provider namespace and raw coordinate fields, as released."""

    model_config = ConfigDict(
        frozen=True, extra="forbid", strict=True, allow_inf_nan=False
    )
    origin: str = Field(min_length=1)
    original_id: str = Field(min_length=1)
    x: float
    y: float


def stations(lines: Iterable[str]) -> dict[int, Station]:
    """Reject ambiguous station IDs and provider-scoped identities."""
    by_id: dict[int, Station] = {}
    seen: set[tuple[str, str]] = set()
    rows = csv.reader(lines, strict=True)
    header = next(rows, list[str]())
    if len(set(header)) != len(header):
        raise ValueError("Duplicate metadata field")
    for row in rows:
        record = dict(zip(header, row, strict=True))
        sid = int(record["ID"])
        station = Station(
            origin=record["O"],
            original_id=record["original_id"],
            x=float(record["X"]),
            y=float(record["Y"]),
        )
        pair = station.origin, station.original_id
        if sid in by_id or pair in seen:
            raise ValueError("Ambiguous station")
        seen.add(pair)
        by_id[sid] = station
    return by_id


def _selected(source: Path, selection: str) -> tuple[Station, ...]:
    region, edges, nodes = _resolve(source, selection)
    with ZipFile(source) as archive:
        info = archive.getinfo(f"product/rivers_meta_{region}.csv")
        if info.file_size > 65536:
            raise ValueError("Oversized metadata")
        roster = stations(archive.read(info).decode("utf-8").splitlines())
    if roster.keys() != edges.keys():
        raise ValueError("Mismatched graph and station domains")
    return tuple(roster[node] for node in nodes)


def identities(source: Path, selection: str) -> tuple[tuple[str, str], ...]:
    """Private station labels for matching records across selections."""
    return tuple(
        (s.origin, s.original_id) for s in _selected(source, selection)
    )


def geography(source: Path, selection: str) -> tuple[tuple[float, float], ...]:
    """Coordinate-only side information for a registered enriched run."""
    return tuple((s.x, s.y) for s in _selected(source, selection))
