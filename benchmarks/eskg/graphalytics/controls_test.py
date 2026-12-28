"""Input constraints and independent sparse graph controls."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from eskg.graphalytics.controls import adjacency, solve
from eskg.graphalytics.validation import verify


class ControlsTest(unittest.TestCase):
    def test_inventory_preserves_repeated_reversed_and_loop_rows(self) -> None:
        from eskg.graphalytics.controls import edge_inventory

        with TemporaryDirectory() as work:
            path = Path(work) / "graph.e"
            path.write_text("4 8\n8 4\n8 4\n8 8\n")
            self.assertEqual(
                edge_inventory(path, weighted=False),
                {"rows": 4, "loops": 1, "descending": 2, "order_errors": 1},
            )

    def test_graph_properties(self) -> None:
        ids = np.array([4, 8, 11], dtype=np.uint64)
        with TemporaryDirectory() as work:
            path = Path(work) / "graph.e"
            for invalid in (
                "4 4 1",
                "4 9 2",
                "8 4 1",
                "4 8 -1",
                "4 8 inf",
                "4 8 nan",
                "4 8",
                "4 8 1\n4 8 2",
            ):
                path.write_text(invalid + "\n")
                with self.assertRaises(ValueError):
                    adjacency(
                        path,
                        ids,
                        invalid.count("\n") + 1,
                        directed=False,
                        weighted=True,
                    )

    def test_direction_isolation_and_zero_weight(self) -> None:
        ids = np.array([4, 8, 11, 16], dtype=np.uint64)
        with TemporaryDirectory() as work:
            path = Path(work) / "graph.e"
            path.write_text("4 8 0\n8 11 2.5\n")
            graph = adjacency(path, ids, 2, directed=True, weighted=True)
            out = solve(graph, "sssp", True, 0)
            verify("sssp", np.array([0.0, 0.0, 2.5, np.inf]), out)
            bfs = solve(graph, "bfs", True, 1)
            limit = 2**63 - 1
            verify("bfs", np.array([limit, 0, 1, limit], dtype=np.uint64), bfs)
            wcc = solve(graph, "wcc", True, None)
            verify("wcc", np.array([7, 7, 7, 8], dtype=np.uint64), wcc)
            verify(
                "sssp",
                np.array([2.5, 2.5, 0.0, np.inf]),
                solve(graph, "sssp", False, 2),
            )


if __name__ == "__main__":
    unittest.main()
