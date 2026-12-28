"""Reacquire a fixed LDBC release before any graph analysis."""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from eskg.graphalytics.archive import acquire
from eskg.graphalytics.worker import Profile, run

# Each pin includes the publisher's descriptor and all expected outputs.
PINS = {
    "cit-Patents": "6e27f218ecc9604df59f4904f71958de74da0395dd0e9d9c2f7a7d322101684c",
    "test-sssp-directed": "97b6b72184e6137af271dd2f3088aa68452510e08b3cea98da860a378bfa9bb6",
    "test-sssp-undirected": "908f7b9c12c4a7b3fb0836547b3cd49543448999ed450c575ede88f1149d7306",
    "kgs": "daa79fe54a6797ab7684b0953dc9bfbf765ecaa4694b62edb93f8e6a681143d6",
    "datagen-7_5-fb": "a097944b06cfea8bf044d083408d92bbd85457de57e204faf5af1fe0fd10ae30",
    "graph500-23": "4cd75f1a710b03689fa14aed10b7bf4eb22ec365e9c9d2834c3849c7b4fe8e6d",
}


def descriptor(folder: Path, graph: str) -> Profile:
    """Bind the exact root, direction, edge schema and reference set."""
    prefix = f"graph.{graph}."
    properties: dict[str, str] = {}
    for line in (folder / f"{graph}.properties").read_text().splitlines():
        if line.strip().startswith(prefix):
            key, value = line.strip().removeprefix(prefix).split("=", 1)
            if key.strip() in properties:
                raise ValueError("Duplicate descriptor field")
            properties[key.strip()] = value.strip()
    if properties["vertex-file"] != f"{graph}.v":
        raise ValueError("Unexpected vertex file")
    if properties["edge-file"] != f"{graph}.e":
        if (
            graph != "test-sssp-undirected"
            or properties["edge-file"] != f"{graph}.v"
        ):
            raise ValueError("Unexpected edge file")
        print(
            "Descriptor discrepancy: test-sssp-undirected.e used instead of the cited .v",
            flush=True,
        )
    directed = {"false": False, "true": True}[properties["directed"]]
    weighted = "edge-properties.names" in properties
    if weighted and (
        properties["edge-properties.names"] != "weight"
        or properties["edge-properties.types"] != "real"
        or properties["sssp.weight-property"] != "weight"
    ):
        raise ValueError("Unsupported weight semantics")
    algorithms = {
        name: int(properties[f"{name}.source-vertex"])
        if name in {"bfs", "sssp"}
        else None
        for name in (
            entry.strip() for entry in properties["algorithms"].split(",")
        )
    }
    published = {
        p.name.removeprefix(f"{graph}-").lower()
        for p in folder.glob(f"{graph}-*")
    }
    if algorithms.keys() != published:
        raise ValueError("Descriptor and reference set disagree")
    return Profile(
        graph,
        int(properties["meta.vertices"]),
        int(properties["meta.edges"]),
        directed,
        weighted,
        algorithms,
    )


def execute(graph: str) -> None:
    """Bind analysis to the reviewed complete archive digest."""
    with TemporaryDirectory() as work:
        root = Path(work)
        digest = acquire(graph, root, PINS[graph])
        print(graph, digest, flush=True)
        members = root / "members"
        run(descriptor(members, graph), members)


if __name__ == "__main__":
    for selected in sys.argv[1:]:
        execute(selected)
