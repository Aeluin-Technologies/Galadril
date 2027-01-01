"""Exhaustive optimum, permutation and admission checks on scarce reviews."""

import unittest
from fractions import Fraction
from itertools import combinations, product

from amarth.knowledge.triage import review_counts, review_shares


class TriageTest(unittest.TestCase):
    """Check all short rosters against literal subsets of willing recipients."""

    def test_conditioned_counts_match_complete_draws(self) -> None:
        for n in range(6):
            panel = (Fraction(1),) + (Fraction(1, 2),) * n + (None,)
            for seats in range(n + 1):
                shares = review_shares(panel, seats + 1)
                draws = tuple(combinations(range(1, n + 1), seats))
                for mask in product((False, True), repeat=n + 2):
                    counts = [
                        sum(mask[i] for i in (0, *draw)) for draw in draws
                    ]
                    self.assertEqual(
                        review_counts(shares, mask),
                        tuple(
                            Fraction(counts.count(i), len(draws))
                            for i in range(sum(mask) + 1)
                        ),
                    )
        self.assertEqual(review_counts((), ()), (Fraction(1),))

    def test_reject_inconsistent_lotteries(self) -> None:
        for shares in (
            (Fraction(1, 3), Fraction(2, 3)),
            (Fraction(1, 2), Fraction()),
            (Fraction(-1), Fraction(2)),
            (Fraction(1, 1 << 256),) * 2,
            (Fraction(),),
        ):
            with self.assertRaises(ValueError):
                review_counts(shares, (True, False))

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
