"""Independent finite contrasts and negative controls for paired inference."""

import unittest
from itertools import product

from science.cooperation.factorial import ARMS, contrasts, lower_bound, paired


class FactorialTest(unittest.TestCase):
    """Treat all outcomes of each independent environment as a single block."""

    def test_pure_three_way_change(self) -> None:
        """Only full cooperation succeeds in this deterministic example."""
        losses = dict.fromkeys(ARMS, 1.0)
        losses["AGEL"] = 0.0
        scores = contrasts(losses)
        for channel in "GEL":
            self.assertEqual(scores[channel], 0.25)
            self.assertEqual(scores["remove_" + channel], 1)
        for pair in ("GE", "GL", "EL"):
            self.assertEqual(scores[pair], 0.5)
        self.assertEqual(scores["GEL"], 1)
        self.assertEqual(scores["full"], 1)

    def test_every_binary_table_reconstructs(self) -> None:
        """The sum of main effects plus one quarter triple equals the diagonal."""
        for vector in product((0.0, 1.0), repeat=8):
            losses = dict(zip(ARMS, vector, strict=True))
            values = contrasts(losses)
            self.assertEqual(
                values["full"],
                sum(values[c] for c in "GEL") + values["GEL"] / 4,
            )
            self.assertEqual(values["full"], losses["A"] - losses["AGEL"])

    def test_no_intersection_of_successes(self) -> None:
        """Even an irrelevant omitted arm invalidates the block."""
        for invalid in (float("nan"), -0.01, 1.01):
            with self.assertRaises(ValueError):
                contrasts(dict.fromkeys(ARMS, invalid))
        with self.assertRaises(ValueError):
            contrasts(dict.fromkeys(ARMS[:-1], 0.0))
        with self.assertRaises(ValueError):
            lower_bound([0.0])
        with self.assertRaises(ValueError):
            lower_bound([-1.01, 0.0])

    def test_bootstrap_retains_matching(self) -> None:
        """Large environmental noise cancels exactly within paired rows."""
        rows = [dict.fromkeys(ARMS, value) for value in (0.0, 0.5, 1.0)]
        result = paired(rows, seed=13)
        self.assertEqual(result["full"].mean, 0)
        self.assertEqual(result["full"].lower, 0)
        self.assertEqual(result["full"].upper, 0)
        self.assertLess(lower_bound([0.02] * 100), 0)
        self.assertAlmostEqual(lower_bound([1.0] * 100), 0.8261134, places=4)


if __name__ == "__main__":
    unittest.main()
