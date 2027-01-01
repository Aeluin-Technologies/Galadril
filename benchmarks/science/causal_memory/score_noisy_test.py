"""Cross-check noisy path scoring with inclusion-exclusion over simple paths."""

import unittest
from fractions import Fraction
from itertools import combinations

from science.causal_memory.score_noisy import score


def _probability(mask: int, answers: tuple[int, ...] = ()) -> Fraction:
    # Each event requires every arc on one simple path.
    paths = (1, 6, 24, 50, 76)
    probabilities = [Fraction(4 if mask & 1 << i else 1, 5) for i in range(7)]
    for arc, answer in enumerate(answers):
        prediction = (mask >> arc) & 1
        probabilities[arc] = (
            Fraction(1, 2)
            if prediction != answer
            else Fraction(16 if answer else 1, 17)
        )
    total = Fraction()
    for size in range(1, 6):
        for selected in combinations(paths, size):
            union = 0
            for event in selected:
                union |= event
            weight = Fraction(1)
            for i, probability in enumerate(probabilities):
                if union & 1 << i:
                    weight *= probability
            total += weight if size % 2 else -weight
    return total


def _frames(*, inspect: bool = False) -> bytes:
    lines: list[str] = []
    for mask in range(128):
        prior = str(_probability(mask))
        stopped = ["-1"] * 3 + [prior] * 4
        adaptive = stopped
        if inspect:
            slots = ((0, 0), (0, 1), (1,), (1,))
            adaptive = [
                "0",
                "1",
                "-1",
                *(str(_probability(mask, a)) for a in slots),
            ]
        lines.append("\t".join([str(mask), prior, *adaptive, *stopped]))
    return ("\n".join(lines) + "\n").encode()


def _paths() -> bytes:
    return "".join(
        f"2\t0\t0\t{x}\t{y}\t0\t0\t0\t0\t0\t0\t3\n"
        for x in range(4)
        for y in range(4)
        if x != y
    ).encode()


class NoisyScoreTest(unittest.TestCase):
    """Check prior-only scoring, complete sets and verification of unused slots."""

    def test_stop(self) -> None:
        """All stopped policies charge zero and share the same estimates."""
        result = score(_frames(), _paths())
        self.assertEqual(result.count(b'"cost":"0"'), 12)
        self.assertIn(b'"questions":12,', result)
        self.assertIn(b'"questions":16384,', result)
        self.assertIn(b'"ece":"0"', result)

    def test_unused_posterior(self) -> None:
        """A fabricated repeated slot must fail even when no inquiry is planned."""
        fields = _frames().split(b"\t", 8)
        fields[6] = b"1"
        with self.assertRaises(ValueError):
            score(b"\t".join(fields), _paths())

    def test_partial_stop(self) -> None:
        """A missing direct edge triggers a second query with probability 4/5 or 1/2."""
        result = score(_frames(inspect=True), _paths())
        self.assertIn(b'"cost":"9/500"', result)
        self.assertEqual(result.count(b'"cost":"3/200"'), 3)

    def test_missing_pair(self) -> None:
        """Sparse ordinals are valid, missing questions within an ordinal are not."""
        with self.assertRaises(ValueError):
            score(_frames(), _paths().split(b"\n", 1)[1])


if __name__ == "__main__":
    unittest.main()
