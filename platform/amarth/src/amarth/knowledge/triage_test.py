"""Exhaustive optimum, permutation and admission checks on scarce reviews."""

import unittest
from fractions import Fraction
from itertools import product

from amarth.knowledge.triage import review_shares


class TriageTest(unittest.TestCase):
    """Check all short rosters against literal subsets of willing recipients."""

    def test_best_subsets(self) -> None:
        options = (None, Fraction(-1), Fraction(), Fraction(1, 3), Fraction(1))
        for scores in product(options, repeat=3):
            for budget in range(4):
                candidates: list[tuple[Fraction, tuple[int, ...]]] = []
                for subset in product((0, 1), repeat=3):
                    if sum(subset) > budget:
                        continue
                    chosen = tuple(
                        g
                        for g, use in zip(scores, subset, strict=True)
                        if use and g is not None and g > 0
                    )
                    if len(chosen) == sum(subset):
                        candidates.append((sum(chosen, Fraction()), subset))
                best = max(v for v, _ in candidates)
                winners = [bits for v, bits in candidates if v == best]
                expected = tuple(
                    Fraction(sum(column), len(winners))
                    for column in zip(*winners, strict=True)
                )
                self.assertEqual(review_shares(scores, budget), expected)

    def test_reject_invalid_contracts_even_without_funding(self) -> None:
        for value in (Fraction(2), Fraction(-2), Fraction(1, 1 << 256)):
            with self.assertRaises(ValueError):
                review_shares((value,), 0)
        for capacity in (-1, True, 2):
            with self.assertRaises(ValueError):
                review_shares((None,), capacity)
        self.assertEqual(review_shares((), 0), ())
        with self.assertRaises(ValueError):
            review_shares((None,) * 4097, 0)


if __name__ == "__main__":
    _ = unittest.main()
