"""Exact finite-world checks for the assignment sensitivity diagnostic."""

import unittest
from fractions import Fraction
from itertools import product
from math import inf, nan

from amarth.trials.assignment import Sensitivity, sensitivity

type Law = tuple[tuple[float, tuple[float, ...]], ...]


def _enumerate(law: Law, outcomes: tuple[float, ...]) -> Sensitivity:
    """Materialize tiny worlds using rational probabilities and direct means."""
    worlds: list[tuple[Fraction, Fraction]] = []
    unsupported = Fraction()
    for weight, probabilities in law:
        for flags in product((False, True), repeat=len(outcomes)):
            mass = Fraction(weight)
            exposed: list[Fraction] = []
            controls: list[Fraction] = []
            for p, y, flag in zip(probabilities, outcomes, flags, strict=True):
                mass *= Fraction(p) if flag else 1 - Fraction(p)
                (exposed if flag else controls).append(Fraction(y))
            if not exposed or not controls:
                unsupported += mass
            else:
                difference = sum(exposed, Fraction()) / len(exposed) - sum(
                    controls, Fraction()
                ) / len(controls)
                worlds.append((mass, difference))
    supported = sum((m for m, _ in worlds), Fraction())
    if not supported:
        return Sensitivity(1.0, None, None)
    mean = sum((m * x for m, x in worlds), Fraction()) / supported
    variance = (
        sum((m * (x - mean) * (x - mean) for m, x in worlds), Fraction())
        / supported
    )
    return Sensitivity(
        float(unsupported / (supported + unsupported)),
        float(mean),
        float(variance),
    )


class AssignmentTest(unittest.TestCase):
    """Check mixture semantics, supported-world conditioning and rejection."""

    def _check(self, result: Sensitivity, expected: Sensitivity) -> None:
        self.assertAlmostEqual(
            result.unsupported, expected.unsupported, delta=1e-14
        )
        for actual, target in (
            (result.mean, expected.mean),
            (result.variance, expected.variance),
        ):
            if actual is None or target is None:
                self.assertIs(actual, target)
            else:
                self.assertAlmostEqual(
                    actual, target, delta=2e-13 * max(1.0, abs(target))
                )

    def test_exact_oracle_and_symmetries(self) -> None:
        """A booking permutation preserves moments and label reversal flips sign."""
        outcomes = (3.0, -4.0, 5.0, 0.125)
        for vector in product((0.0, 0.25, 0.5, 1.0), repeat=4):
            law = ((0.25, vector), (0.75, (0.875, 0.0, 0.25, 1.0)))
            expected = _enumerate(law, outcomes)
            self._check(sensitivity(law, outcomes), expected)
            reverse = tuple((w, p[::-1]) for w, p in law[::-1])
            self._check(sensitivity(reverse, outcomes[::-1]), expected)
            complement = tuple((w, tuple(1 - x for x in p)) for w, p in law)
            self.assertIsNotNone(expected.mean)
            if expected.mean is not None:
                self._check(
                    sensitivity(complement, outcomes),
                    Sensitivity(
                        expected.unsupported, -expected.mean, expected.variance
                    ),
                )

    def test_shared_quality_before_conditioning(self) -> None:
        """Identical marginals do not imply identical support or variance."""
        y = (2.0, 5.0)
        shared = ((0.5, (0.0, 0.0)), (0.5, (1.0, 1.0)))
        self._check(sensitivity(shared, y), Sensitivity(1.0, None, None))
        self._check(
            sensitivity(((1.0, (0.5, 0.5)),), y), Sensitivity(0.5, 0.0, 9.0)
        )
        weighted = ((0.4, (1.0, 0.0)), (0.6, (0.25, 0.75)))
        self._check(sensitivity(weighted, y), _enumerate(weighted, y))

    def test_small_variance_and_rare_support(self) -> None:
        """Retain cancellations, large offsets and rare supported assignments."""
        y = (2.0**50, 2.0**50 + 1, 2.0**50 - 1)
        law = ((1.0, (1.0, 0.0, 2.0**-40)),)
        self._check(sensitivity(law, y), _enumerate(law, y))
        rare = ((1.0, (2.0**-48, 2.0**-49, 0.0)),)
        self._check(sensitivity(rare, y), _enumerate(rare, y))
        hard = ((1.0, (0.0, 1.0, 1.0)),)
        self._check(sensitivity(hard, y), Sensitivity(0.0, 0.0, 0.0))

    def test_upper_limits_without_enumeration(self) -> None:
        """A balanced exchangeable law with one nonzero outcome at maximum size."""
        law = ((1.0 / 109, (0.5,) * 24),) * 109
        result = sensitivity(law, (1.0,) + (0.0,) * 23)
        self.assertAlmostEqual(result.unsupported, 2.0**-23, delta=1e-20)
        self.assertIsNotNone(result.mean)
        if result.mean is not None:
            self.assertAlmostEqual(result.mean, 0.0, delta=1e-14)
        self.assertIsNotNone(result.variance)
        if result.variance is not None:
            self.assertGreater(result.variance, 0.0)

    def test_centering_cannot_collapse_distinct_outcomes(self) -> None:
        """Recover the group difference even when floating-point centering fails."""
        y = (2.0**60, 1.0, 2.0**60, 2.0)
        law = ((1.0, (1.0, 1.0, 0.0, 0.0)),)
        self.assertEqual(_enumerate(law, y), Sensitivity(0.0, -0.5, 0.0))
        self.assertEqual(sensitivity(law, y), _enumerate(law, y))
        mixture = ((0.75, (0.5,) * 4), (0.25, (0.0, 0.25, 1.0, 0.1)))
        self.assertEqual(
            sensitivity(mixture, y[::-1]), _enumerate(mixture, y[::-1])
        )

    def test_cancellation_without_nearby_values(self) -> None:
        """Well-separated responses can still have nearly equal group means."""
        y = (1.0, 2.0**60, 2.0**58, 3.0 * 2.0**58)
        law = ((1.0, (1.0, 1.0, 0.0, 0.0)),)
        self.assertEqual(_enumerate(law, y), Sensitivity(0.0, 0.5, 0.0))
        self.assertEqual(sensitivity(law, y), _enumerate(law, y))
        close = (1.0, 0.0, 1e-30, 1.0)
        self.assertEqual(sensitivity(law, close), _enumerate(law, close))

    def test_unrepresentable_moments(self) -> None:
        """Reject a numerically lost support or overflowing conditional moment."""
        with self.assertRaises(ArithmeticError):
            sensitivity(((1.0, (1e-25, 0.0)),), (1.0, 0.0))
        with self.assertRaises(ArithmeticError):
            sensitivity(((1.0, (0.5, 0.5)),), (1e300, -1e300))
        with self.assertRaises(ArithmeticError):
            sensitivity(((1.0, (0.5, 0.5)),), (1e-300, -1e-300))
        with self.assertRaises(ArithmeticError):
            sensitivity(((1.0, (1.0, 1e-300, 1e-300)),), (1.0, 0.0, 2.0))

    def test_invalid_inputs(self) -> None:
        """Reject invalid probabilities, mass, dimensions and nonfinite evidence."""
        y = (1.0, 0.0)
        law: Law = ((1.0, y),)
        for bad in (
            (),
            law * 110,
            ((0.75, y),),
            ((0.0, y),),
            ((1.0, (1.0,)),),
            ((True, y),),
            ((inf, y),),
            ((nan, y),),
            ((-0.1, y), (1.1, y)),
        ):
            with self.assertRaises(ValueError):
                sensitivity(bad, y)
        for value in (True, nan, inf, -inf, 1.01, -0.01):
            with self.assertRaises(ValueError):
                sensitivity(((1.0, (value, 0.5)),), y)
        for outcomes in ((True, 0.0), (nan, 0.0), (inf, 0.0), (-inf, 0.0)):
            with self.assertRaises(ValueError):
                sensitivity(law, outcomes)
        for n in (0, 1, 25):
            with self.assertRaises(ValueError):
                sensitivity(((1.0, (0.5,) * n),), (0.0,) * n)


if __name__ == "__main__":
    unittest.main()
