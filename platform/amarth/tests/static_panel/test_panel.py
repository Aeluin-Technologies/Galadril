"""Scientific accounting for partial graphs and paired replay."""

import unittest
from dataclasses import replace
from unittest.mock import patch

from amarth.discovery.constraint import StaticDesign

from report import summarize
from static_panel import Counts, evaluate, measure, truth


class PanelTest(unittest.TestCase):
    def test_chain(self) -> None:
        """A fabricated chain direction is visible even with perfect adjacency."""
        directed = ((0, -1, 0, 0), (1, 0, -1, 0), (0, 1, 0, -1), (0, 0, 1, 0))
        result = measure("pc", truth(3, "pc"), directed)
        self.assertEqual(result.skeleton, Counts(3, 0, 0))
        self.assertEqual(result.unsupported, 6)
        self.assertEqual(result.shd, 3)
        self.assertIsNone(result.marks.f1())

    def test_pag(self) -> None:
        """Resolving one circle and losing a compelled mark are separate errors."""
        changed = ((0, -1, 0, 0), (1, 0, 2, 0), (0, 1, 0, 1), (0, 0, 2, 0))
        result = measure("fci", truth(4, "fci"), changed)
        self.assertEqual(result.unsupported, 1)
        self.assertEqual(result.shd, 2)
        self.assertEqual(result.marks, Counts(3, 0, 1))

    def test_misses(self) -> None:
        """Abstention contributes all compelled marks to unconditional misses."""
        result = measure("ges", truth(1, "ges"), None)
        self.assertEqual(result.skeleton, Counts(0, 0, 3))
        self.assertEqual(result.marks, Counts(0, 0, 6))
        self.assertEqual(result.marks.f1(), 0)
        self.assertEqual(result.shd, 3)

    def test_aggregate(self) -> None:
        """A missing graph reduces unconditional recall and breaks replay."""
        trial = evaluate(1, 0, 1)[0]
        expected = truth(1, trial.method)
        success = replace(
            trial,
            status="matched",
            actual=expected,
            reference=expected,
            score=measure(trial.method, expected, expected),
            control=Counts(3, 0, 0),
        )
        missing = replace(
            success,
            repetition=2,
            status="abstained",
            actual=None,
            score=measure(trial.method, expected, None),
            control=Counts(0, 0, 3),
        )
        # Fabricate archive records from development data, never draw holdout rows.
        result = summarize(
            [
                replace(success if i % 2 else missing, split=2, repetition=i)
                for i in range(1, 101)
            ]
        )
        self.assertFalse(result.clean_replay)
        self.assertFalse(result.recovery_thresholds)
        self.assertEqual(result.skeleton.recall, 0.5)
        self.assertEqual(result.accepted_skeleton.recall, 1.0)
        self.assertEqual(result.control_difference, (0.0, 0.0))

    def test_adapter_errors(self) -> None:
        """A broken adapter cannot erase a successful independent replay."""
        for error in (
            RuntimeError("crash"),
            ValueError("Invalid endpoint axes"),
            ValueError("Unsupported causal-learn version"),
        ):
            with (
                self.subTest(error=error),
                patch("static_panel.fit_static", side_effect=error),
            ):
                row = evaluate(1, 0, 1)[0]
                self.assertIsNotNone(row.reference)
                self.assertIsNone(row.actual)
                self.assertEqual(row.status, "failed")
                self.assertEqual(row.reference_status, "ok")
                self.assertTrue(row.adapter_status.startswith("failed:"))
        with patch(
            "static_panel.fit_static",
            side_effect=ValueError("Singular covariance"),
        ):
            row = evaluate(1, 0, 1)[0]
            self.assertEqual(row.status, "abstained")
            self.assertIsNotNone(row.reference)

    def test_reference_errors(self) -> None:
        """The direct call may fail without preventing adapter execution."""
        with patch("static_panel._official", side_effect=RuntimeError("crash")):
            row = evaluate(1, 0, 1)[0]
        self.assertIsNotNone(row.actual)
        self.assertIsNone(row.reference)
        self.assertEqual(row.status, "failed")
        self.assertEqual(row.adapter_status, "ok")
        self.assertTrue(row.reference_status.startswith("failed:"))

    def test_refusal_reason(self) -> None:
        """Field names in validation text cannot authorize a refusal."""
        with self.assertRaises(ValueError) as problem:
            StaticDesign.model_validate({"causal_sufficiency": False})
        with patch("static_panel.StaticDesign", side_effect=problem.exception):
            self.assertEqual(evaluate(4, 0, 1)[0].status, "unexpected_refusal")

    def test_archive_shape(self) -> None:
        """Require complete holdout coverage even on all-refusal records."""
        row = evaluate(1, 0, 1)[0]
        archive = [replace(row, repetition=i, split=2) for i in range(1, 101)]
        invalid = [
            [],
            archive[:-1],
            [replace(t, split=0) for t in archive],
            [
                replace(
                    t,
                    score=None,
                    control=None,
                    status="refused",
                    actual=None,
                    reference=None,
                )
                for t in archive
            ],
            [replace(t, case=5) for t in archive],
        ]
        for index, records in enumerate(invalid):
            with self.subTest(index=index), self.assertRaises(ValueError):
                summarize(records)
        invalid_match = replace(archive[0], reference=None)
        self.assertFalse(summarize([invalid_match, *archive[1:]]).clean_replay)

    def test_replay(self) -> None:
        """Use only the development split to exercise all official providers."""
        for case in range(1, 7):
            trials = evaluate(case, 0, 1)
            self.assertEqual(len(trials), 3)
            for trial in trials:
                with self.subTest(case=case, method=trial.method):
                    refused = case > 4 or (case == 4 and trial.method != "fci")
                    self.assertEqual(
                        trial.status, "refused" if refused else "matched"
                    )
                    self.assertEqual(trial.actual, trial.reference)
                    self.assertEqual(trial.score is None, refused)
                    if case == 6:
                        self.assertTrue(0 < trial.units < 2048)


if __name__ == "__main__":
    unittest.main()
