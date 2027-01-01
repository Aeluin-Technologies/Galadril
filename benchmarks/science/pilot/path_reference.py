"""Publish directed path labels only in the isolated reference action."""

import unittest
from pathlib import Path

from science.evidence import publish
from science.pilot.network import pinned_panels, topology


class PathReference(unittest.TestCase):
    """Reconstruct the frozen ordering independently of forecast availability."""

    def test_reference(self) -> None:
        graph, roster = pinned_panels(
            Path(__file__).parent / "replay/product.zip"
        )
        self.assertTrue(roster)
        publish("topology.tsv", topology(graph, roster))


if __name__ == "__main__":
    unittest.main()
