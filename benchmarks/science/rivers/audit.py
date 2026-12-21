"""Audit pinned graph membership, observation gaps and matched flood windows."""

import json
import sys
from collections.abc import Iterator
from datetime import datetime
from hashlib import sha256
from itertools import islice
from pathlib import Path
from statistics import median

from science.contracts import Observation, csv_bytes
from science.rivers import geography, identities, labels, observations
from science.rivers.graph import REGIONS, graph, groups
from science.store import Dataset, verify


def audit(source: Path) -> None:
    """Emit deterministic JSON lines for the private scientific audit."""
    lock = Path(__file__).with_name("lock.json")
    dataset = Dataset.model_validate_json(lock.read_bytes())
    verify(dataset.artifacts[0], source)
    for region in REGIONS:
        edges = graph(source, region)
        print(
            json.dumps(
                dict(
                    region=region,
                    nodes=len(edges),
                    links=sum(map(len, edges.values())),
                    cohorts={
                        p: len(groups(edges, p))
                        for method in ("random", "confounder", "root_cause")
                        for size in (3, 5)
                        for p in (f"{method}_{size}",)
                    },
                )
            )
        )
    east, flood = "east:random_3:68", "flood:random_3:0"
    if (
        identities(source, east) != identities(source, flood)
        or geography(source, east) != geography(source, flood)
        or labels(source, east) != labels(source, flood)
    ):
        raise ValueError("Incompatible shift windows")
    for selection in (
        "bav:random_3:0",
        "east:random_3:0",
        "east:confounder_3:0",
    ):
        _profile(observations(source, selection), selection, 8640)
    series = observations(source, east)
    cursor = 0
    for year in range(2019, 2024):
        offset = (datetime(year, 9, 9) - datetime(2019, 1, 1)).days * 96
        _profile(series, east, 3010, offset - cursor)
        cursor = offset + 3010
    _profile(observations(source, flood), flood, 3010)


def _profile(
    stream: Iterator[Observation], selection: str, size: int, offset: int = 0
) -> None:
    rows = tuple(islice(stream, offset, offset + size))
    if len(rows) != size:
        raise ValueError("Incomplete river series")
    for count in (96, 672, size):
        channels = [
            [
                float(row.values[j][1])
                for row in rows[:count]
                if row.values[j][1]
            ]
            for j in range(3)
        ]
        print(
            json.dumps(
                dict(
                    selection=selection,
                    count=count,
                    sha256=sha256(csv_bytes(rows[:count])).hexdigest(),
                    start=rows[0].timestamp,
                    end=rows[count - 1].timestamp,
                    missing=[count - len(c) for c in channels],
                    medians=[median(c) if c else None for c in channels],
                    peaks=[max(c, default=None) for c in channels],
                ),
                allow_nan=False,
            )
        )


if __name__ == "__main__":
    audit(Path(sys.argv[1]))
