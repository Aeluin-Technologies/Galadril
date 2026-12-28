"""Falsification checks for private joins and paired comparison denominators."""

import unittest
from dataclasses import replace

from science.registers.cohorts import ENVIRONMENTS, SUBJECTS, cohort
from science.registers.estimation import Fit
from science.registers.grading import Trial, grade, responses_for
from science.registers.provider import train


class GradingTest(unittest.TestCase):
    def test_outcome_tape_cannot_reorder_exposures(self) -> None:
        rows, truth = cohort("stable", 0)
        model = train()
        fixed = model.predict(rows)
        pins = tuple(s.pin for s in fixed)
        altered = tuple(replace(t, baseline=t.baseline + 100) for t in truth)
        self.assertNotEqual(
            responses_for(pins, truth), responses_for(pins, altered)
        )
        self.assertEqual(model.predict(rows), fixed)
        for wrong in (truth[::-1], truth[:-1], cohort("damaged", 0)[1]):
            with self.assertRaises(ValueError):
                responses_for(pins, wrong)
        with self.assertRaises(ValueError):
            responses_for(pins[:-1], truth[:-1])

    def test_all_refusals_cost_one_regardless_of_other_arm(self) -> None:
        trials: list[Trial] = []
        for i in range(ENVIRONMENTS):
            _, truth = cohort("stable", i)
            correct = tuple(t.assigned for t in truth)
            flat = Fit(correct, "conditional", 1.0, 1.0, 1.0, 0.0, 0, 0)
            refused = Fit(
                (None,) * SUBJECTS, "unresolved", None, None, None, 1.0, 0, 0
            )
            trials.append(Trial(i, truth, flat, refused))
        result = grade("stable", trials)
        self.assertEqual(result["loss_reduction"], -1.0)
        self.assertEqual(result["ci95"], [-1.0, -1.0])
        self.assertEqual(
            result["assignment_disagreements"], ENVIRONMENTS * SUBJECTS
        )
        for wrong in (trials[:-1], trials[::-1], [trials[0]] * ENVIRONMENTS):
            with self.assertRaises(ValueError):
                grade("stable", wrong)


if __name__ == "__main__":
    unittest.main()
