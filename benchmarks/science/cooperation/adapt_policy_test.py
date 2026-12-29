"""Small checks of prior odds, audit evidence and outcome-free routing."""

import unittest
from dataclasses import replace
from math import nan

from science.cooperation.adapt_policy import Channel, choose

_RIGHT = (0, 1) * 6
_GOOD = (0.1, 0.9) * 12
_BAD = (0.9, 0.1) * 12
_FAIR = (0.5,) * 24


def _channel(values: tuple[float, ...]) -> Channel:
    return Channel(values, values, values, values, values)


class PolicyTest(unittest.TestCase):
    def test_strong_evidence_can_overrule_history(self) -> None:
        result = choose((_channel(_BAD), _channel(_GOOD)), 0, 1, False, _RIGHT)
        self.assertEqual(result.forecasts["history"], _BAD[12:])
        self.assertEqual(result.forecasts["challenge"], _GOOD[12:])
        self.assertLess(result.weights["critical"].historical, 1e-8)
        self.assertAlmostEqual(result.forecasts["critical"][0], 0.1, places=8)
        self.assertGreater(result.weights["adaptive"].aligned, 0.5)

    def test_uninformative_audit_preserves_declared_odds(self) -> None:
        a = _channel(_FAIR[:12] + _GOOD[12:])
        b = _channel(_FAIR[:12] + _BAD[12:])
        result = choose((a, b), 0, 1, False, _RIGHT)
        self.assertAlmostEqual(result.weights["critical"].historical, 0.8)
        self.assertAlmostEqual(result.forecasts["critical"][0], 0.26)
        self.assertAlmostEqual(result.forecasts["current"][0], 0.5)
        self.assertAlmostEqual(
            choose((a, b), 0, 0, True, _RIGHT).forecasts["critical"][0], 0.5
        )

    def test_weights_never_depend_on_test_assignments_or_scores(self) -> None:
        a = _channel(_GOOD)
        b = _channel(_BAD)
        changed = replace(b, exact=b.exact[:12] + _GOOD[12:])
        self.assertEqual(
            choose((a, b), 1, 0, False, _RIGHT).weights,
            choose((a, changed), 1, 0, False, _RIGHT).weights,
        )
        left = choose((a, b), 0, 0, False, _RIGHT)
        right = choose((a, b), 1, 0, False, _RIGHT)
        for key in ("current", "without_history"):
            self.assertEqual(left.forecasts[key], right.forecasts[key])

    def test_neutral_or_copied_evidence(self) -> None:
        fair = choose((_channel(_FAIR), _channel(_FAIR)), 0, 0, False, _RIGHT)
        self.assertEqual(len(fair.forecasts), 13)
        for values in fair.forecasts.values():
            for value in values:
                self.assertAlmostEqual(value, 0.5)
        copy = _channel((1.0,) * 24)
        warned = choose((copy, copy), 0, 0, False, _RIGHT)
        self.assertAlmostEqual(warned.forecasts["calibrated"][0], 0.5, places=5)
        self.assertEqual(warned.weights["without_li"].collective, 0)

    def test_invalid_prior_and_probabilities(self) -> None:
        good = _channel(_GOOD)
        for x in (nan, -0.01, 1.1, True):
            with self.assertRaises(ValueError):
                replace(good, flat=(x,) * 24)
        for bits in (_RIGHT[:-1], (2,) * 12, (True,) * 12):
            with self.assertRaises(ValueError):
                choose((good, good), 0, 0, False, bits)
        with self.assertRaises(ValueError):
            choose((good, good), 2, 0, False, _RIGHT)


if __name__ == "__main__":
    unittest.main()
