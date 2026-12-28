"""Regression probes for independent inference outputs and decision rules."""

import unittest
from dataclasses import replace
from unittest.mock import patch

import numpy as np

from science.amarth_calibration.experiment import (
    MANIFEST,
    ProtocolV1,
    run_trial,
)
from science.amarth_calibration.providers import Matrix, Prediction
from science.amarth_calibration.scoring import (
    Attempt,
    Estimate,
    grade,
    summarize,
)


class _PartialInference:
    """Inject exactly one extraction failure without changing the fit."""

    def __init__(self, fail: str) -> None:
        self.fail = fail

    def fit(self, **kwargs: object) -> None:
        pass

    def effect(self, X: Matrix, **kwargs: object) -> Matrix:
        return np.ones(len(X), dtype=np.float64)

    def ate_inference(self, X: Matrix, **kwargs: object) -> "_PartialInference":
        return self

    def pvalue(self) -> object:
        if self.fail == "p":
            raise ArithmeticError
        if self.fail == "masked":
            return np.ma.array([0.04], mask=[True])
        return 0.04

    def conf_int_mean(self, *, alpha: float) -> tuple[float, float]:
        return 0.2, 1.8

    def effect_interval(
        self, X: Matrix, **kwargs: object
    ) -> tuple[float, float]:
        if self.fail == "low" and X.item() < 0:
            raise RuntimeError
        return 0.3, 1.7


class EvidenceTest(unittest.TestCase):
    def test_six_bounds_are_mandatory_even_for_matching_point_estimates(
        self,
    ) -> None:
        from science.amarth_calibration.experiment import interval_error

        reference = Estimate(
            mean=1.0,
            slope=1.0,
            p=0.01,
            interval=(0.8, 1.2),
            low=(0.3, 0.7),
            high=(1.3, 1.7),
        )
        self.assertEqual(interval_error(reference, reference), 0.0)
        for missing in (
            replace(reference, interval=None),
            replace(reference, low=None),
            replace(reference, high=None),
        ):
            with self.subTest(missing=missing):
                self.assertIsNone(interval_error(reference, missing))
                self.assertIsNone(interval_error(missing, reference))
                self.assertIsNone(interval_error(missing, missing))
        for altered in (
            replace(reference, interval=(0.6, 1.2)),
            replace(reference, interval=(0.8, 1.4)),
            replace(reference, low=(0.1, 0.7)),
            replace(reference, low=(0.3, 0.9)),
            replace(reference, high=(1.1, 1.7)),
            replace(reference, high=(1.3, 1.9)),
        ):
            error = interval_error(altered, reference)
            if error is None:
                self.fail("An observed discrepancy needs a magnitude")
            self.assertAlmostEqual(error, 0.2)

    def test_interval_panel_changes_only_the_registered_streams(self) -> None:
        from science.amarth_calibration.experiment import load

        legacy = load()
        prospective = load(intervals=True)
        self.assertEqual(legacy.split, {"replay": 1, "calibration": 2})
        self.assertEqual(prospective.split, {"replay": 3, "calibration": 4})
        unrelated = {"profile", "historical_base", "split"}
        self.assertEqual(
            legacy.model_dump(exclude=unrelated),
            prospective.model_dump(exclude=unrelated),
        )

    def test_partial_extraction_preserves_independent_evidence(self) -> None:
        design = ProtocolV1.model_validate_json(MANIFEST.read_bytes())
        prediction = Prediction(
            estimate=Estimate(mean=1.0, slope=0.0, p=0.04),
            effects=[1.0] * design.score_samples,
        )
        for fail, reason in (
            ("p", "p.ArithmeticError"),
            ("masked", "p.ValueError"),
            ("low", "low.RuntimeError"),
        ):
            with (
                self.subTest(fail=fail),
                patch(
                    "econml.dml.LinearDML", return_value=_PartialInference(fail)
                ),
                patch(
                    "science.amarth_calibration.experiment.adapter",
                    return_value=prediction,
                ),
            ):
                trial = run_trial(design, "replay", "linear", 0)
                if trial.official.score is None:
                    self.fail("A failed inference must preserve the point")
                result = trial.official.score.estimate
                self.assertEqual(result.inference_errors, (reason,))
                self.assertEqual(result.mean, 1.0)
                self.assertEqual(result.interval, (0.2, 1.8))
                self.assertEqual(result.high, (0.3, 1.7))
                self.assertEqual(
                    result.low, None if fail == "low" else (0.3, 1.7)
                )
                self.assertEqual(result.p, 0.04 if fail == "low" else None)
                self.assertEqual(trial.p_availability_changed, fail != "low")
                self.assertEqual(trial.maximum_delta, 0.0)

    def test_missing_adapter_point_is_unexplained(self) -> None:
        design = ProtocolV1.model_validate_json(MANIFEST.read_bytes())
        with (
            patch(
                "econml.dml.LinearDML", return_value=_PartialInference("none")
            ),
            patch(
                "science.amarth_calibration.experiment.adapter",
                return_value=None,
            ),
        ):
            trial = run_trial(design, "replay", "null", 0)
        self.assertIsNone(trial.amarth.refusal)
        self.assertEqual(trial.amarth.error, "missing_estimate")
        self.assertTrue(trial.p_availability_changed)

    def test_identical_but_wrong_results_fail_statistical_criteria(
        self,
    ) -> None:
        from science.amarth_calibration.verdict import panel, threshold

        estimate = Estimate(mean=1.0, slope=0.0, p=0.01, interval=(0.5, 1.5))
        score = grade(estimate, [1.0], x=[0.0], center=0.0, linear=False)
        row = Attempt(ns=1, score=score)
        cell = summarize([row] * 2000)
        decision = panel("calibration", "null", cell)
        self.assertEqual(decision["points"], "pass")
        self.assertEqual(decision["null_rejection"], "fail")
        self.assertEqual(decision["coverage"], "fail")
        self.assertEqual(decision["coverage_at_minus_half"], "unavailable")
        self.assertEqual(
            panel("replay", "null", cell)["coverage"], "descriptive"
        )
        self.assertEqual(threshold("calibration", 0.0, 0.0), "pass")
        self.assertEqual(threshold("calibration", 0.01, 0.0), "fail")
        self.assertEqual(threshold("calibration", 0.11, 0.10), "fail")
        self.assertNotEqual(threshold("calibration", None, 0.10), "pass")

    def test_incomplete_inference_cannot_pass_wilson_gate(self) -> None:
        from science.amarth_calibration.verdict import panel

        def draw(p: float | None) -> Attempt:
            estimate = Estimate(mean=0.0, slope=0.0, p=p)
            score = grade(estimate, [0.0], x=[0.0], center=0.0, linear=False)
            return Attempt(ns=1, score=score)

        rows = [draw(0.01)] * 100 + [draw(0.8)] * 1900
        complete = panel("calibration", "null", summarize(rows))
        self.assertEqual(complete["null_rejection"], "pass")
        self.assertEqual(complete["coverage"], "unavailable")
        rows[-1] = draw(None)
        partial = panel("calibration", "null", summarize(rows))
        self.assertEqual(partial["null_rejection"], "incomplete")
        self.assertEqual(partial["points"], "pass")


if __name__ == "__main__":
    unittest.main()
