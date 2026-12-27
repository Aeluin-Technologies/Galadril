"""Bounded controls over approved Graphalytics releases."""

import json
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

import pyarrow as pa
import pyarrow.csv as csv
from eskg.graphalytics.analytics import DAMPING, ITERATIONS, analyze
from eskg.graphalytics.controls import (
    adjacency,
    edge_inventory,
    solve,
    source_index,
)
from eskg.graphalytics.validation import ALGORITHMS, results, verify, vertex_ids


@dataclass(frozen=True)
class Profile:
    """Dataset-specific release descriptors, fixed before a control run."""

    graph: str
    vertices: int
    edges: int
    directed: bool
    weighted: bool
    algorithms: dict[str, int | None]

    def __post_init__(self) -> None:
        if not self.algorithms or not self.algorithms.keys() <= ALGORITHMS:
            raise ValueError("Invalid reference set")
        if "sssp" in self.algorithms and not self.weighted:
            raise ValueError("Weighted input required")
        for algorithm, source in self.algorithms.items():
            if (algorithm in {"bfs", "sssp"}) != (source is not None):
                raise ValueError("Unexpected root specification")


def check_inventory(profile: Profile, stats: dict[str, int]) -> bool:
    """Return whether a pinned undirected release mixes endpoint orientations.

    The release adapter checks the whole archive SHA-256 first. Preserve
    descriptor discrepancies without silently adding or discarding rows.
    """
    if stats["loops"] or stats["order_errors"]:
        raise ValueError("Invalid edge order or loop")
    if stats["rows"] != profile.edges:
        if (
            profile.graph,
            profile.vertices,
            profile.edges,
            profile.directed,
            profile.weighted,
            stats["rows"],
            stats["descending"],
        ) != (
            "cit-Patents",
            3774768,
            16518948,
            True,
            False,
            16518947,
            16518209,
        ):
            raise ValueError("Unexpected edge count")
    if profile.directed or not stats["descending"]:
        return False
    if (
        profile.graph,
        profile.vertices,
        profile.edges,
        profile.weighted,
        stats["descending"],
    ) != ("graph500-23", 4610222, 129333677, False, 63951071):
        raise ValueError("Unexpected reversed undirected input")
    return True


def run(profile: Profile, folder: Path) -> None:
    """Check publisher outputs and replay supported pairs via SciPy."""
    start = perf_counter_ns()
    vertices = vertex_ids(folder / f"{profile.graph}.v")
    if vertices.size != profile.vertices:
        raise ValueError("Publisher vertex count mismatch")
    stats = edge_inventory(
        folder / f"{profile.graph}.e", weighted=profile.weighted
    )
    print(
        json.dumps(
            {"graph": profile.graph, "declared": profile.edges, **stats}
        ),
        flush=True,
    )
    mixed_orientation = check_inventory(profile, stats)
    graph = adjacency(
        folder / f"{profile.graph}.e",
        vertices,
        stats["rows"],
        directed=profile.directed or mixed_orientation,
        weighted=profile.weighted,
    )
    if mixed_orientation and graph.multiply(graph.transpose()).nnz:
        raise ValueError("Undirected edge repeated in reverse")
    load_ns = perf_counter_ns() - start
    for algorithm, source in profile.algorithms.items():
        reference = folder / f"{profile.graph}-{algorithm.upper()}"
        root = source_index(vertices, source) if source is not None else None
        before_read = perf_counter_ns()
        expected = results(reference, algorithm, vertices)
        if root is not None and expected[root] != 0:
            raise ValueError("Publisher source distance is not zero")
        reference_ns = perf_counter_ns() - before_read
        report: dict[str, str | int] = {
            "graph": profile.graph,
            "algorithm": algorithm,
            "vertices": profile.vertices,
            "edges": stats["rows"],
            "declared_edges": profile.edges,
            "mixed_orientation": int(mixed_orientation),
            "shared_load_ns": load_ns,
            "reference_read_ns": reference_ns,
            "evidence": "reference-domain-and-coverage-only",
        }
        traversal = algorithm in {"bfs", "sssp", "wcc"}
        if traversal or profile.graph != "graph500-23":
            if algorithm == "pr":
                report.update(iterations=ITERATIONS, damping=str(DAMPING))
            elif algorithm == "cdlp":
                report["max_iterations"] = ITERATIONS
            with TemporaryDirectory() as work:
                output = Path(work) / "candidate"
                before = perf_counter_ns()
                values = (
                    solve(graph, algorithm, profile.directed, root)
                    if traversal
                    else analyze(graph, algorithm, profile.directed, vertices)
                )
                computed = perf_counter_ns()
                csv.write_csv(
                    pa.table({"vertex": vertices, "value": values}),
                    str(output),
                    write_options=csv.WriteOptions(
                        include_header=False, delimiter=" "
                    ),
                )
                written = perf_counter_ns()
                verify(
                    algorithm, expected, results(output, algorithm, vertices)
                )
                validated = perf_counter_ns()
                report.update(
                    {
                        "evidence": "supplemental-scipy-all-vertices",
                        "algorithm_ns": computed - before,
                        "output_ns": written - computed,
                        "validation_ns": validated - written,
                        "isolated_load_plus_compute_and_output_ns": load_ns
                        + written
                        - before,
                    }
                )
        print(json.dumps(report, sort_keys=True), flush=True)
    print(
        json.dumps(
            {
                "graph": profile.graph,
                "whole_control_wall_ns": perf_counter_ns() - start,
            }
        ),
        flush=True,
    )
