"""Scientific accounting for partial graphs and paired replay."""

import unittest
from dataclasses import replace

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
        result = summarize([success, missing])
        self.assertFalse(result.clean_replay)
        self.assertFalse(result.recovery_thresholds)
        self.assertEqual(result.skeleton.recall, 0.5)
        self.assertEqual(result.accepted_skeleton.recall, 1.0)
        self.assertEqual(result.control_difference, (0.0, 0.0))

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
