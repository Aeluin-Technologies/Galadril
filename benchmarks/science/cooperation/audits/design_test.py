"""Exact finite-population checks for the two-phase allocation estimator."""

import unittest
from itertools import combinations, product
from statistics import mean, pvariance

from science.cooperation.audits.design import (
    Release,
    Verification,
    estimate,
    positions,
)


class DesignTest(unittest.TestCase):
    """Enumerate assignments and samples, including one-group realizations."""

    def test_bias_and_conditional_variance(self) -> None:
        expectations: list[float] = []
        for allocation in product((0, 1), repeat=4):
            outcomes = tuple(
                base + z * effect
                for base, z, effect in zip(
                    (1.0, -2.0, 0.5, 3.0),
                    allocation,
                    (0.0, -1.0, 3.0, 2.0),
                    strict=True,
                )
            )
            scores = tuple(1.0 - z for z in allocation)
            checks = tuple(Verification(i, z) for i, z in enumerate(allocation))
            target = estimate(scores, outcomes, checks)
            samples = [
                estimate(scores, outcomes, rows)
                for rows in combinations(checks, 2)
            ]
            self.assertAlmostEqual(target.variance, 0)
            self.assertAlmostEqual(mean(s.value for s in samples), target.value)
            self.assertAlmostEqual(
                mean(s.variance for s in samples),
                pvariance(s.value for s in samples),
            )
            expectations.append(target.value)
        self.assertAlmostEqual(mean(expectations), 1.0)

    def test_exact_budget_and_no_substitution(self) -> None:
        for index in range(100):
            checks = tuple(Verification(i, 1) for i in positions(index))
            sample = Release("seal", "source", index, checks)
            self.assertEqual(len({v.index for v in sample.checks}), 6)
            with self.assertRaises(ValueError):
                Release("seal", "source", index, checks[:-1])
            with self.assertRaises(ValueError):
                Release("seal", "source", index, checks[::-1])

    def test_location_and_reordering(self) -> None:
        scores = (0.3, 0.4, 0.6, 0.7)
        checks = (Verification(0, 1), Verification(1, 1))
        first = estimate(scores, (1.0, 3.0, 4.0, 0.0), checks)
        second = estimate(scores, (5.0, 7.0, 8.0, 4.0), checks[::-1])
        self.assertAlmostEqual(first.value, second.value)
        self.assertAlmostEqual(first.variance, second.variance)

    def test_missing_duplicate_outside_or_invalid(self) -> None:
        one = Verification(0, 1)
        for checks in ((), (one,), (one, one), (one, Verification(4, 0))):
            with self.assertRaises(ValueError):
                estimate((0.5,) * 4, (1.0,) * 4, checks)
        with self.assertRaises(ValueError):
            Verification(1, 2)
        for p in (float("nan"), -0.01, 1.01):
            with self.assertRaises(ValueError):
                estimate((p, 0.5), (0.0, 1.0), (one, Verification(1, 0)))


if __name__ == "__main__":
    unittest.main()
