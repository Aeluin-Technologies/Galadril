"""Provider shape and scientific contract tests."""

import unittest

import numpy as np
from amarth.discovery.constraint import Rows, stable_pc
from pydantic import TypeAdapter


class DiscoveryTest(unittest.TestCase):
    def test_bad_provider_marks(self) -> None:
        """Reject wrong shape, partial absence, composites and duplicate edges."""
        from amarth.discovery.constraint import read_edges, read_endpoints

        for raw in (
            [[0]],
            [[0, 0], [1, 0]],
            [[0, 4], [1, 0]],
            [[0, "2"], [1, 0]],
        ):
            with self.assertRaises(ValueError):
                read_endpoints(raw, 2, circles=True)
        with self.assertRaises(ValueError):
            read_edges([], ((0, 2), (1, 0)))

    def test_static_profiles(self) -> None:
        """Preserve different equivalence marks from the same observations."""
        from amarth.discovery.constraint import fit_static

        data = np.random.default_rng(42).normal(size=(2048, 4))
        data[:, 1] += 0.8 * data[:, 0] - 0.7 * data[:, 2]
        data[:, 3] += 0.9 * data[:, 1]
        rows = TypeAdapter(Rows).validate_python(data.tolist())
        pc = fit_static(rows, "pc")
        fci = fit_static(rows, "fci")
        self.assertEqual(pc.matrix, stable_pc(rows))
        self.assertEqual(fci.matrix[0][1], 2)
        self.assertIsNotNone(pc.separators)
        self.assertIsNone(fci.separators)
        self.assertEqual(len(fci.edges), 3)
        self.assertEqual(len(pc.tests), 24)

    def test_bad_rows(self) -> None:
        """Reject constant columns and small or ragged studies before fitting."""
        for rows in [
            ((0.0, 1.0, 2.0),) * 256,
            ((0.0, 1.0, 2.0),),
            ((0.0, 1.0),) * 255 + ((2.0,),),
        ]:
            with self.assertRaises(ValueError):
                stable_pc(rows)

    def test_collider(self) -> None:
        """Keep both compelled heads and the missing outer adjacency."""
        x = np.random.default_rng(42).normal(size=(2048, 3))
        x[:, 1] += 0.8 * x[:, 0] - 0.7 * x[:, 2]
        rows = TypeAdapter(Rows).validate_python(x.tolist())
        self.assertEqual(stable_pc(rows), ((0, -1, 0), (1, 0, 1), (0, -1, 0)))


if __name__ == "__main__":
    unittest.main()
