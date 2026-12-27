"""Bounded controls over approved Graphalytics releases."""

import json
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

import pyarrow as pa
import pyarrow.csv as csv
from eskg.graphalytics.controls import adjacency, solve, source_index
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


def run(profile: Profile, folder: Path) -> None:
    """Check publisher outputs and replay supported pairs via SciPy."""
    start = perf_counter_ns()
    vertices = vertex_ids(folder / f"{profile.graph}.v")
    if vertices.size != profile.vertices:
        raise ValueError("Publisher vertex count mismatch")
    graph = adjacency(
        folder / f"{profile.graph}.e",
        vertices,
        profile.edges,
        directed=profile.directed,
        weighted=profile.weighted,
    )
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
            "edges": profile.edges,
            "shared_load_ns": load_ns,
            "reference_read_ns": reference_ns,
            "evidence": "reference-domain-and-coverage-only",
        }
        if algorithm in {"bfs", "sssp", "wcc"}:
            with TemporaryDirectory() as work:
                output = Path(work) / "candidate"
                before = perf_counter_ns()
                values = solve(graph, algorithm, profile.directed, root)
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
