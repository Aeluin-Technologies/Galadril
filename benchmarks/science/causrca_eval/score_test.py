"""Contract checks against the causRCA unsupervised ranking protocol."""

import unittest
from itertools import permutations

from science.causrca_eval import score


class ScoreTests(unittest.TestCase):
    def test_multi_cause(self) -> None:
        """Both causes must occur in the first n+k-1 positions."""
        for rank in permutations("abcd"):
            for k in (1, 3, 5):
                result = score(("a", "b"), rank, k)
                positions = sorted(rank.index(node) + 1 for node in "ab")
                self.assertEqual(result.hit, positions[-1] <= k + 1)
                expected = sum(
                    i / pos for i, pos in enumerate(positions, 1) if pos <= k
                ) / min(k, 2)
                if result.ap is None:
                    self.fail("A nonempty ranking must have an AP score")
                self.assertAlmostEqual(result.ap, expected)

    def test_abstention(self) -> None:
        """The upstream hit denominator and MAP denominator differ."""
        result = score(("a",), (), 1)
        self.assertFalse(result.hit)
        self.assertIsNone(result.ap)

    def test_invalid(self) -> None:
        for causes, ranking, k in [
            ((), ("a",), 1),
            (("a",), ("a", "a"), 1),
            (("a", "a"), ("a",), 1),
            (("a",), ("a",), 0),
        ]:
            with self.assertRaises(ValueError):
                score(causes, ranking, k)


if __name__ == "__main__":
    unittest.main()
