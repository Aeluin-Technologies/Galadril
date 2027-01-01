"""Independent finite-corner oracle for robust conditional gains."""

import unittest
from fractions import Fraction
from itertools import permutations, product

from amarth.knowledge.conditional import lower_gain

type Vector = tuple[Fraction, ...]
_ZERO = Fraction()
_ONE = Fraction(1)
_HALF = Fraction(1, 2)
_TINY = Fraction("1e-30")


def _corners(
    prior: Vector,
    contamination: Fraction,
    low: Vector,
    high: Vector,
    gains: Vector,
) -> Fraction | None:
    """Enumerate vertices of both domains, including zero-mass histories.

    Numerator and denominator interpolate with the same nonnegative weights
    over simplex vertices and box corners. For positive denominators the
    ratio is therefore a convex combination of the corner ratios.
    """
    values: list[Fraction] = []
    for vertex in range(len(prior)):
        weights = tuple(
            (1 - contamination) * p + contamination * int(i == vertex)
            for i, p in enumerate(prior)
        )
        for corner in product((False, True), repeat=len(prior)):
            mass = tuple(
                w * (high[i] if corner[i] else low[i])
                for i, w in enumerate(weights)
            )
            total = sum(mass, _ZERO)
            if not total:
                return None
            values.append(
                sum(
                    (m * g for m, g in zip(mass, gains, strict=True)),
                    _ZERO,
                )
                / total
            )
    return min(values)


class ConditionalGainTest(unittest.TestCase):
    """Check exact bounds without sharing any optimizer implementation."""

    def test_small_boxes(self) -> None:
        """Cover fixed, overlapping, zero and nonuniform likelihoods."""
        prior = (Fraction(1, 6), Fraction(1, 3), _HALF)
        gains = (Fraction(-7, 3), _ZERO, Fraction(5, 11))
        intervals = (
            (_ZERO, _ZERO),
            (_ZERO, _ONE),
            (_HALF, _HALF),
            (Fraction(1, 7), _HALF),
            (_HALF, _ONE),
            (_ONE, _ONE),
        )
        for box in product(intervals, repeat=3):
            low = tuple(pair[0] for pair in box)
            high = tuple(pair[1] for pair in box)
            for epsilon in (_ZERO, Fraction(2, 5), _ONE):
                with self.subTest(box=box, epsilon=epsilon):
                    args = prior, epsilon, low, high, gains
                    expected = _corners(*args)
                    actual = lower_gain(*args)
                    self.assertEqual(actual, expected)
                    if expected is not None:
                        self.assertIsInstance(actual, Fraction)

    def test_zero_mass_at_one_vertex(self) -> None:
        """One impossible history suffices, even when other models allow it."""
        p = (_HALF, _HALF)
        low = (_ZERO, _ONE)
        high = (_ONE, _ONE)
        gains = (_ONE, -_ONE)
        self.assertIsNone(lower_gain(p, _ONE, low, high, gains))
        self.assertEqual(lower_gain(p, 1 - _TINY, low, high, gains), -_ONE)
        self.assertIsNone(lower_gain(p, _ZERO, (_ZERO, _ZERO), high, gains))

    def test_single_world(self) -> None:
        """A tiny positive history preserves the exact signed constant."""
        gain = Fraction(-1, 13)
        for epsilon in (_ZERO, _HALF, _ONE):
            self.assertEqual(
                lower_gain((_ONE,), epsilon, (_TINY,), (_ONE,), (gain,)),
                gain,
            )

    def test_permutation_and_nesting(self) -> None:
        """Relabeling is immaterial and larger uncertainty cannot improve a floor."""
        p = (Fraction(1, 5), Fraction(3, 10), _HALF)
        low = (Fraction(1, 9), Fraction(2, 7), Fraction(1, 3))
        high = (_ONE, _HALF, Fraction(5, 6))
        gains = (Fraction(2, 3), Fraction(-5, 7), Fraction(1, 11))
        expected = _corners(p, _HALF, low, high, gains)
        for order in permutations(range(3)):
            a, b, c, d = (
                tuple(vector[i] for i in order)
                for vector in (p, low, high, gains)
            )
            self.assertEqual(lower_gain(a, _HALF, b, c, d), expected)
        previous = max(gains)
        for epsilon in (_ZERO, Fraction(1, 7), _HALF, _ONE):
            fixed = lower_gain(p, epsilon, low, low, gains)
            robust = lower_gain(p, epsilon, low, high, gains)
            if fixed is None or robust is None:
                self.fail(
                    "Strictly positive likelihoods guarantee a defined ratio"
                )
            self.assertLessEqual(robust, fixed)
            self.assertLessEqual(robust, previous)
            previous = robust
        self.assertEqual(previous, min(gains))


if __name__ == "__main__":
    unittest.main()
