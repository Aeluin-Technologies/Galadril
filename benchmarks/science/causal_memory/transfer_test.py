"""Synthetic calibration contracts independent of the protected cut."""

import unittest
from fractions import Fraction

from science.causal_memory.transfer import Sample, fit, split, views


class TransferTest(unittest.TestCase):
    """Keep calibration roles disjoint and decisions coupled."""

    def test_whole_components_before_filtering(self) -> None:
        samples = (
            Sample(0, 1, -1, -2, -1),
            Sample(0, 0, 1, 0, 1),
            Sample(1, 0, 0, -1, 1),
            Sample(2, 1, 1, 1, 1),
            Sample(3, 0, 0, 1, 1),
        )
        self.assertEqual(split(samples), {0, 3})
        self.assertEqual(fit(samples), fit(tuple(reversed(samples))))
        with self.assertRaises(ValueError):
            _ = fit(samples[-1:])

    def test_both_views_use_only_observable_bits(self) -> None:
        self.assertEqual(
            views(0, -1), (("lag", "open", 1), ("flow", "open", 0))
        )
        self.assertEqual(
            views(1, 0), (("lag", "unique", 0), ("flow", "opposite", 1))
        )
        self.assertEqual(views(1, -2), ())
        self.assertEqual(views(-1, -1), ())

    def test_empty_and_separated_cells(self) -> None:
        self.assertEqual(len(fit(())), 5)
        for policy in fit(()):
            self.assertEqual(policy.epsilon, 1)
            self.assertFalse(policy.nominal or policy.guard)
        samples = tuple(
            Sample(i, (i // 2) % 2, 1, 1, (i // 2) % 2) for i in range(24)
        )
        for policy in fit(samples):
            if policy.stratum in ("unique", "same"):
                self.assertEqual(policy.p, Fraction(1, 2))
                self.assertEqual(policy.yes, Fraction(13, 14))
                self.assertEqual(policy.no, Fraction(1, 14))
                self.assertTrue(policy.guard and policy.nominal)
            else:
                self.assertFalse(policy.guard or policy.nominal)


if __name__ == "__main__":
    _ = unittest.main()
