"""Verify the archive and read the single approved topology, without inference."""

import unittest
from hashlib import file_digest
from pathlib import Path

from science.evidence import publish
from science.pilot.network import project
from science.rivers.graph import graph


class BavariaTopology(unittest.TestCase):
    """Emit anonymous histograms only. No raw station or attribute leaves the job."""

    def test_scoped_network(self) -> None:
        source = Path(__file__).parent / "replay/product.zip"
        with source.open("rb") as stream:
            self.assertEqual(
                file_digest(stream, "sha256").hexdigest(),
                "4f779fa9222653af092046eacba39a955cc65638bfb70fb7e31a32d9d8373b55",
            )
        edges = graph(source, "bav")
        self.assertEqual(
            (len(edges), sum(map(len, edges.values()))), (494, 490)
        )
        shapes: list[str] = []
        classes: list[str] = []
        reports: list[str] = []
        for n in (3, 4):
            t = project(edges, n)
            self.assertEqual(
                t.groups, t.non_simple + t.cycles + t.cliques + t.sets.total()
            )
            if n == 3:
                self.assertEqual(t.groups, 1008)
            row = (
                n,
                t.groups,
                t.non_simple,
                t.cycles,
                t.cliques,
                t.questions,
                t.nodes,
                t.edges,
                t.node_occurrences,
                t.edge_occurrences,
            )
            reports.append("\t".join(map(str, row)))
            for key, amount in sorted(t.sets.items()):
                codes = ".".join(map(str, key))
                shapes.append(f"{n}\t{codes}\t{amount}")
            for code, amount in sorted(t.histogram.items()):
                classes.append(f"{n}\t{code}\t{amount}")
        for name, rows in (
            ("classes", classes),
            ("groups", shapes),
            ("roster", reports),
        ):
            publish(f"bav-{name}.tsv", ("\n".join(rows) + "\n").encode("ascii"))


if __name__ == "__main__":
    unittest.main()
