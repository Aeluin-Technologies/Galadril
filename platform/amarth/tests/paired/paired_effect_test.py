"""Analytic controls for the isolated paired assignment posterior."""

import unittest
from math import exp, inf, nan
from statistics import NormalDist

from paired_effect import estimate

_CERTAIN = (1.0, 0.0) * 6
_DATA = tuple(float(i - 6) / 4 for i in range(12))
_Q = (0.8, 0.7, 0.4) * 4
_LEVELS = (0.0, 0.5, 1.0)


class PairedEffectTest(unittest.TestCase):
    """Check mixture semantics independently of the numerical implementation."""

    def test_known_assignment(self) -> None:
        """All policies recover the normal posterior with known orientations."""
        reference = NormalDist(-1.5 / 12.25, 1 / 3.5)
        for eta in _LEVELS:
            result = estimate(_CERTAIN, _DATA, eta)
            self.assertAlmostEqual(result.mean, reference.mean, places=11)
            self.assertAlmostEqual(
                result.lower, reference.inv_cdf(0.025), places=10
            )
            self.assertAlmostEqual(
                result.upper, reference.inv_cdf(0.975), places=10
            )
            self.assertAlmostEqual(
                result.positive, 1 - reference.cdf(0), places=11
            )

    def test_power_inside_integral(self) -> None:
        """Only one orientation varies, exposing the power and conditional variance."""
        q = (0.2,) + (1.0,) * 11
        differences = (2.0, 3.0) + (0.0,) * 10
        high = NormalDist(5 / 12.25, 1 / 3.5)
        low = NormalDist(1 / 12.25, 1 / 3.5)
        for eta in _LEVELS:
            odds = 0.25 * exp(12 * eta * eta / (0.25 + 12 * eta))
            weight = odds / (1 + odds)
            result = estimate(q, differences, eta)
            self.assertAlmostEqual(
                result.mean,
                weight * high.mean + (1 - weight) * low.mean,
                places=11,
            )
            for point, expected in (
                (result.lower, 0.025),
                (result.upper, 0.975),
                (0.0, 1 - result.positive),
            ):
                self.assertAlmostEqual(
                    weight * high.cdf(point) + (1 - weight) * low.cdf(point),
                    expected,
                    places=11,
                )

    def test_unanchored_orientation(self) -> None:
        """Symmetric evidence carries no sign information even with strong responses."""
        for eta in _LEVELS:
            result = estimate((0.5,) * 12, (4.0,) * 12, eta)
            self.assertAlmostEqual(result.mean, 0.0, places=11)
            self.assertAlmostEqual(result.lower, -result.upper, places=10)
            self.assertAlmostEqual(result.positive, 0.5, places=11)

    def test_relabeling(self) -> None:
        """A simultaneous record swap preserves the posterior, unlike sign reversal."""
        flipped = tuple(1 - p for p in _Q)
        reversed_data = tuple(-d for d in _DATA)
        for eta in _LEVELS:
            ref = estimate(_Q, _DATA, eta)
            opposite = estimate(flipped, _DATA, eta)
            self.assertAlmostEqual(opposite.mean, -ref.mean, places=11)
            self.assertAlmostEqual(opposite.lower, -ref.upper, places=10)
            self.assertAlmostEqual(opposite.upper, -ref.lower, places=10)
            self.assertAlmostEqual(
                opposite.positive, 1 - ref.positive, places=11
            )
            for same in (
                estimate(flipped, reversed_data, eta),
                estimate(_Q[::-1], _DATA[::-1], eta),
            ):
                self.assertAlmostEqual(same.mean, ref.mean, places=11)
                self.assertAlmostEqual(same.lower, ref.lower, places=10)
                self.assertAlmostEqual(same.upper, ref.upper, places=10)
                self.assertAlmostEqual(same.positive, ref.positive, places=11)

    def test_invalid_inputs(self) -> None:
        """Reject wrong lengths, probabilities, types and policy values."""
        for item in (nan, inf, -inf, True):
            with self.assertRaises(ValueError):
                _ = estimate(_Q, (item,) + _DATA[1:], 0.5)
        for item in (-0.1, 1.1, inf, nan, True):
            with self.assertRaises(ValueError):
                _ = estimate((item,) + _Q[1:], _DATA, 0.5)
        for item in (-0.1, 0.25, 1.1, inf, nan, False):
            with self.assertRaises(ValueError):
                _ = estimate(_Q, _DATA, item)
        for size in (11, 13):
            with self.assertRaises(ValueError):
                _ = estimate((0.5,) * size, _DATA, 0.5)
            with self.assertRaises(ValueError):
                _ = estimate(_Q, (0.0,) * size, 1.0)


if __name__ == "__main__":
    _ = unittest.main()
