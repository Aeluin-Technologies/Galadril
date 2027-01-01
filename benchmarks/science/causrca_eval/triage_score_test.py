"""Characterize grouping and counterfactual rankings before replay."""

import unittest
from fractions import Fraction

from science.causrca_eval.triage_score import allocation, estimate, merit


class TriageScoreTest(unittest.TestCase):
    """Distinguish scenario mass, decision gain and probability of improving."""

    def test_equal_weight_for_repeated_scenarios(self) -> None:
        cell = estimate((("x", Fraction(1)),) * 3 + (("y", Fraction(-1, 2)),))
        if cell is None:
            self.fail("Two training scenarios supplied")
        self.assertEqual(
            type(cell).model_validate_json(cell.model_dump_json()), cell
        )
        self.assertEqual(cell.scenarios, 2)
        self.assertEqual(cell.gain, Fraction(1, 4))
        self.assertEqual(cell.rate, Fraction(1, 2))
        self.assertIsNone(estimate(()))

    def test_strict_improvement_and_abstention(self) -> None:
        self.assertEqual(merit(("x", "z"), ("x", "y", "z")), Fraction(5, 6))
        self.assertEqual(merit(("x",), ()), Fraction(0))
        with self.assertRaises(ValueError):
            merit(("x",), ("x", "x"))

    def test_spend_matching_and_no_positive_forecast(self) -> None:
        eligible = (True, True, False, True)
        values = (Fraction(1, 2), Fraction(-1), None, None)
        plans = allocation(eligible, values, 2)
        self.assertEqual(plans["select"], (1, 0, 0, 0))
        self.assertEqual(plans["positive"], plans["select"])
        self.assertEqual(
            plans["uniform"],
            (Fraction(1, 3), Fraction(1, 3), 0, Fraction(1, 3)),
        )
        self.assertEqual(
            allocation(eligible, (None,) * 4, 3)["uniform"], (0, 0, 0, 0)
        )
        with self.assertRaises(ValueError):
            allocation((False,), (Fraction(1),), 1)


if __name__ == "__main__":
    _ = unittest.main()
