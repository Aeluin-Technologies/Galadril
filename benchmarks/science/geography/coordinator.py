"""Freeze all station predictions before selecting any private graph."""

import json
import sys
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from science.geography.method import Coordinates, Frozen, Matrix
from science.metrics import identity
from science.river_eval import Batch, score
from science.rivers.graph import REGIONS, Graph, Nodes, graph, groups
from science.rivers.projection import Station, stations
from science.store import Dataset, verify

_PILOT = (
    "east:confounder_3:0",
    "east:random_3:0",
    "flood:confounder_3:0",
    "flood:random_3:0",
    "east:random_3:68",
)


def _roster(source: Path, region: str) -> dict[int, Station]:
    with ZipFile(source) as archive:
        raw = archive.read(f"product/rivers_meta_{REGIONS[region]}.csv")
    return dict(sorted(stations(raw.decode().splitlines()).items()))


def _coordinates(roster: dict[int, Station]) -> tuple[tuple[float, float], ...]:
    return tuple((s.x, s.y) for s in roster.values())


def _identity(
    east: dict[int, Station], flood: dict[int, Station], result: Frozen
) -> dict[str, object]:
    units = list(east.values()) + list(flood.values())
    truth = {
        str(i): json.dumps([r.origin, r.original_id])
        for i, r in enumerate(units)
    }
    aliases = {
        str(i): str(j)
        for i, j in enumerate((*range(len(east)), *range(len(flood))))
    }
    estimates = {str(i): str(n) for i, n in enumerate(result.identity)}
    return dict(
        records=len(units),
        exact_xy=asdict(identity(truth, estimates)),
        local_alias=asdict(identity(truth, aliases)),
    )


def _grade(
    root: Path,
    edges: Graph,
    roster: dict[int, Station],
    matrix: Matrix,
    panels: tuple[Nodes, ...],
) -> dict[str, float]:
    order = {n: i for i, n in enumerate(roster)}
    if (
        order.keys() != edges.keys()
        or len(matrix) != len(order)
        or any(len(row) != len(order) for row in matrix)
    ):
        raise ValueError("Mismatched panels")
    predictions = tuple(
        tuple(tuple(matrix[order[i]][order[j]] for j in nodes) for i in nodes)
        for nodes in panels
    )
    truth = tuple(
        tuple(tuple(int(i in edges[j]) for j in nodes) for i in nodes)
        for nodes in panels
    )
    return score(root, Batch(predictions=predictions, labels=truth))


def main(args: list[str]) -> None:
    """Create the method input or grade all registered panels in one batch."""
    action, cache, model = args
    lock = Path(__file__).resolve().parents[1] / "rivers" / "lock.json"
    pin = Dataset.model_validate_json(lock.read_bytes()).artifacts[0]
    source = Path(cache) / pin.sha256
    verify(pin, source)
    east = _roster(source, "east")
    flood = _roster(source, "flood")
    inputs = Coordinates(
        east=_coordinates(east), flood=_coordinates(flood)
    ).model_dump_json()
    if action == "prepare":
        print(inputs)
        return
    if action != "grade":
        raise ValueError("Invalid phase")
    data = sys.stdin.buffer.read(16777217)
    if len(data) > 16777216:
        raise ValueError("Oversized predictions")
    result = Frozen.model_validate_json(data)
    if result.sha256 != sha256(inputs.encode()).hexdigest():
        raise ValueError("Wrong roster")
    model_root = Path(model)
    pilot: dict[str, dict[str, float]] = {}
    summaries: dict[str, dict[str, float]] = {}
    overlap = groups(graph(source, "flood"), "random_3")
    for region, roster, matrix in (
        ("east", east, result.east),
        ("flood", flood, result.flood),
    ):
        edges = graph(source, region)
        for key in _PILOT:
            area, family, index = key.split(":")
            if area == region:
                nodes = groups(edges, family)[int(index)]
                pilot[key] = _grade(model_root, edges, roster, matrix, (nodes,))
        panels = groups(edges, "random_3")
        matched = tuple(nodes for nodes in panels if set(nodes) <= flood.keys())
        if len(matched) != 129 or matched != overlap:
            raise ValueError("Unexpected overlap")
        summaries[region] = _grade(model_root, edges, roster, matrix, matched)
    print(
        json.dumps(
            dict(
                input_sha256=result.sha256,
                prediction_sha256=sha256(data).hexdigest(),
                identity=_identity(east, flood, result),
                pilot=pilot,
                matched_129=summaries,
            ),
            allow_nan=False,
            sort_keys=True,
            indent=2,
        )
    )


if __name__ == "__main__":
    main(sys.argv[1:])
