"""Contract checks for the river projection and private graph."""

import unittest
from itertools import combinations

from science.rivers.graph import Graph, adjacency, groups
from science.rivers.projection import project, stations


class RiverTests(unittest.TestCase):
    def test_graph_shape(self) -> None:
        graph: Graph = {1: (2, 3), 2: (4,), 3: (), 4: ()}
        self.assertEqual(groups(graph, "confounder_3"), ((1, 2, 3),))
        self.assertEqual(groups(graph, "root_cause_3"), ((1, 2, 4),))
        self.assertEqual(groups(graph, "random_3"), ((1, 2, 3), (1, 2, 4)))

    def test_connected_subsets(self) -> None:
        for size in range(3, 8):
            graph: Graph = {
                n: (n + 1,) if n + 1 < size else () for n in range(size)
            }
            expected = tuple(
                t for t in combinations(range(size), 3) if max(t) - min(t) == 2
            )
            self.assertEqual(groups(graph, "random_3"), expected)

    def test_opaque_station_projection(self) -> None:
        rows = list(
            project(
                iter(
                    ["datetime,3,100,2,1\n", "2019-01-01 00:00:00,,91,1.30,2\n"]
                ),
                (1, 2, 3),
            )
        )
        self.assertEqual(
            rows[0].values, (("x0", "2"), ("x1", "1.30"), ("x2", ""))
        )
        self.assertEqual(rows[0].timestamp, "2019-01-01 00:00:00")

    def test_invalid_series(self) -> None:
        for value in ("NaN", "inf", "label", "2,3"):
            with self.assertRaises(ValueError):
                list(
                    project(
                        iter(
                            [
                                "datetime,3,2,1\n",
                                f"2019-01-01 00:00:00,0,1,{value}\n",
                            ]
                        ),
                        (1, 2, 3),
                    )
                )

    def test_no_pickle_execution(self) -> None:
        with self.assertRaises(ValueError):
            adjacency(b"cos\nsystem\n.")

    def test_numeric_successors_only(self) -> None:
        raw = b"\x80\x04\x8c\x04_adj}(K\x01}K\x02}(h\x01K\x01usK\x02}u\x8c\x05_succ."
        self.assertEqual(adjacency(raw), {1: (2,), 2: ()})

    def test_private_provider_namespace(self) -> None:
        header = "ID,O,original_id,X,Y\n"
        rows = [header, "1,A,id_42,50,12\n", "2,B,id_42,51,13\n"]
        self.assertEqual(stations(rows)[1].origin, "A")
        with self.assertRaises(ValueError):
            stations([*rows, "3,B,id_42,52,13\n"])


if __name__ == "__main__":
    unittest.main()
