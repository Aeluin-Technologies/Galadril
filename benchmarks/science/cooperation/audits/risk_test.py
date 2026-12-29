"""Cross-check exhaustive audit risk on synthetic panels with known multiplicities."""

import unittest
from math import comb, fsum
from statistics import variance
from unittest.mock import patch

from science.cooperation.audits.design import Verification, estimate, residuals
from science.cooperation.audits.risk import Risk, risk


class RiskTest(unittest.TestCase):
    """Distinguish the distribution of estimates from an estimated variance."""

    def test_exact_weighted_orbit_with_partial_clipping(self) -> None:
        """Three exchangeable blocks give an independent 28-cell reference."""
        scores = (0.25, 0.75, 0.5) * 8
        outcomes = (-1.0, 0.5, 2.0) * 8
        labels = (1, 0, 1) * 8
        cells: list[tuple[int, float]] = []
        for a in range(7):
            for b in range(7 - a):
                counts = (a, b, 6 - a - b)
                checks = tuple(
                    Verification(i, labels[i])
                    for j, count in enumerate(counts)
                    for i in range(j, 3 * count, 3)
                )
                weight = comb(8, a) * comb(8, b) * comb(8, counts[2])
                cells.append((weight, estimate(scores, outcomes, checks).value))
        n = sum(w for w, _ in cells)
        self.assertEqual(n, 134596)
        mean = fsum(w * v for w, v in cells) / n
        actual = risk(scores, outcomes, labels, -1.0)
        self.assertAlmostEqual(actual.mean, mean, delta=1e-10)
        self.assertAlmostEqual(
            actual.variance,
            fsum(w * (v - mean) ** 2 for w, v in cells) / n,
            delta=1e-10,
        )
        self.assertAlmostEqual(
            actual.mse,
            fsum(w * (v + 1) ** 2 for w, v in cells) / n,
            delta=1e-10,
        )
        self.assertAlmostEqual(
            actual.capped,
            fsum(w * min(1.0, (v + 1) ** 2) for w, v in cells) / n,
            delta=1e-10,
        )
        self.assertLess(actual.capped, min(1.0, actual.mse))

    def test_distinct_residuals_and_reversal(self) -> None:
        scores = tuple(i / 23 for i in range(24))
        outcomes = tuple(i * i / 80 for i in range(24))
        labels = (1, 1, 0) * 8
        census = tuple(Verification(i, z) for i, z in enumerate(labels))
        target = estimate(scores, outcomes, census).value
        expected = variance(residuals(scores, outcomes, census)) / 8
        for direction in (1, -1):
            actual = risk(
                scores[::direction],
                outcomes[::direction],
                labels[::direction],
                1.0,
            )
            self.assertAlmostEqual(actual.mean, target, delta=1e-10)
            self.assertAlmostEqual(actual.variance, expected, delta=1e-10)
            self.assertAlmostEqual(
                actual.mse, expected + (target - 1) ** 2, delta=1e-10
            )

    def test_one_group_is_not_refused(self) -> None:
        actual = risk((0.0,) * 24, (2.0,) * 24, (0,) * 24, 1.0)
        self.assertEqual(
            (actual.mean, actual.variance, actual.mse, actual.capped),
            (0.0, 0.0, 1.0, 1.0),
        )

    def test_inconsistent_second_moment_stops_grading(self) -> None:
        """A correct mean and variance must not hide corrupt squared errors."""
        with (
            patch(
                "science.cooperation.audits.risk._enumerate",
                return_value=Risk(0.0, 0.0, 0.5, 0.5),
            ),
            self.assertRaises(ArithmeticError),
        ):
            _ = risk((0.5,) * 24, (0.0,) * 24, (1,) * 24, 1.0)

    def test_unrepresentable_losses_are_not_silently_capped(self) -> None:
        with self.assertRaises(ValueError):
            _ = risk((0.5,) * 24, (0.0,) * 24, (1,) * 24, 1e300)
        with self.assertRaises(ValueError):
            _ = risk((0.5,) * 24, (1e308,) * 24, (0,) * 24, 0.0)

    def test_invalid_grade_or_incomplete_vectors(self) -> None:
        x = (0.5,) * 24
        z = (0,) * 24
        for n in (0, 23, 25):
            with self.assertRaises(ValueError):
                _ = risk((0.5,) * n, (1.0,) * n, (0,) * n, 0.0)
        for value in (float("nan"), float("inf"), float("-inf"), True):
            with self.assertRaises(ValueError):
                _ = risk(x, (value, *x[1:]), z, 0.0)
            with self.assertRaises(ValueError):
                _ = risk(x, x, z, value)
        for p in (float("nan"), 1.01, -0.01, True):
            with self.assertRaises(ValueError):
                _ = risk((*x[:-1], p), x, z, 0.0)
        for label in (-1, 2, True):
            with self.assertRaises(ValueError):
                _ = risk(x, x, (*z[:-1], label), 0.0)
        with self.assertRaises(ValueError):
            _ = risk(x, x[1:], z, 0.0)
        with self.assertRaises(ValueError):
            _ = risk(x, x, z[1:], 0.0)


if __name__ == "__main__":
    unittest.main()
