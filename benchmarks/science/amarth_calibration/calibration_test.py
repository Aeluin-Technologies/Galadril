"""Independent controls for matched contrasts and incomplete inference."""

import unittest
from math import sqrt

from science.amarth_calibration.scoring import (
    Attempt,
    Estimate,
    grade,
    losses,
    summarize,
)


class CalibrationTest(unittest.TestCase):
    def test_population_truth_cannot_replace_observed_modifier_average(
        self,
    ) -> None:
        """A shifted mean changes the target even with the true slope."""
        result = Estimate(
            mean=1.5,
            slope=1.0,
            p=0.05,
            interval=(1.4, 1.6),
            low=(0.4, 0.6),
            high=(1.6, 1.8),
        )
        effects = result.predict([-1.0, 0.0, 1.0], center=0.5)
        self.assertEqual(effects, [0.0, 1.0, 2.0])
        score = grade(
            result,
            effects,
            x=[-1.0, 0.0, 1.0],
            center=0.5,
            linear=True,
        )
        self.assertEqual(score.mean_error, 0.0)
        self.assertEqual(score.slope_error, 0.0)
        self.assertEqual(score.pehe, 0.0)
        self.assertTrue(score.covered)
        self.assertTrue(score.low_covered)
        self.assertFalse(score.high_covered)
        self.assertFalse(score.rejected)

    def test_missing_coverage_and_failures_keep_distinct_denominators(
        self,
    ) -> None:
        result = Estimate(mean=0.0, slope=0.0, p=None)
        score = grade(
            result, [1.0, 3.0], x=[0.0, 0.5], center=0.25, linear=False
        )
        self.assertAlmostEqual(score.pehe, sqrt(5))
        summary = summarize(
            [
                Attempt(ns=1, score=score),
                Attempt(ns=2, refusal="no_support"),
                Attempt(ns=3, error="ValueError"),
            ]
        )
        self.assertEqual(summary.planned, 3)
        self.assertEqual(summary.accepted, 1)
        self.assertEqual(summary.refusals, 1)
        self.assertEqual(summary.errors, 1)
        self.assertEqual(summary.coverage.n, 0)
        self.assertIsNone(summary.coverage.rate)
        self.assertIsNone(summary.rejection.rate)
        self.assertIsNone(summary.mean.standardized_bias)

    def test_standardized_bias_uses_sample_error_spread(self) -> None:
        values = losses([0.0, 2.0])
        if values.rmse is None or values.standardized_bias is None:
            self.fail("A non-degenerate error sample must have both metrics")
        self.assertAlmostEqual(values.rmse, sqrt(2))
        self.assertAlmostEqual(values.standardized_bias, 1 / sqrt(2))
        self.assertEqual(losses([0.0, 0.0]).standardized_bias, 0)
        self.assertIsNone(losses([1.0, 1.0]).standardized_bias)
        self.assertIsNone(losses([]).rmse)

    def test_invalid_predictions_and_ambiguous_attempts_fail_closed(
        self,
    ) -> None:
        with self.assertRaises(ValueError):
            Attempt(ns=1, refusal="no_support", error="crash")
        with self.assertRaises(ValueError):
            Estimate(mean=1.0, slope=0.0, p=-0.1)
        with self.assertRaises(ValueError):
            Estimate(mean=1.0, slope=0.0, p=None, interval=(2.0, 1.0))
        result = Estimate(mean=0.0, slope=1.0, p=None)
        for predictions in ([], [0.0, 0.1], [float("nan")]):
            with (
                self.subTest(predictions=predictions),
                self.assertRaises(ValueError),
            ):
                grade(result, predictions, x=[0.1], center=0.1, linear=True)


if __name__ == "__main__":
    unittest.main()
