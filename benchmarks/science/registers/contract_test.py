"""Falsification checks for a two-record conditional decision."""

import unittest
from itertools import product

from science.registers.cohorts import Comparison
from science.registers.decisions import choice, contrast, loss, validate_order
from science.registers.provider import train


class RegisterTest(unittest.TestCase):
    def test_scoring_is_row_local_under_the_frozen_training_artifact(
        self,
    ) -> None:
        model = train()
        rows = tuple(
            Comparison(f"{i:064x}", (0, 0, 0), pattern)
            for i, pattern in enumerate(product((0, 1), repeat=3))
        )
        scores = model.predict(rows)
        self.assertEqual(model.predict(rows[::-1]), scores[::-1])
        self.assertEqual(len({s.model for s in scores}), 1)
        self.assertEqual(len({s.pin for s in scores}), len(rows))
        self.assertTrue(all(0 < s.probability < 1 for s in scores))

    def test_exact_ties_are_never_silently_assigned(self) -> None:
        self.assertIsNone(choice(0.5))
        self.assertEqual(choice(0.49), 0)
        self.assertEqual(choice(0.51), 1)
        for invalid in (-0.1, 1.1, float("nan")):
            with self.assertRaises(ValueError):
                choice(invalid)

    def test_one_missing_assignment_refuses_the_whole_contrast(self) -> None:
        y = (3.0, 7.0, 9.0)
        for decisions in ((1, None, 0), (1, 1, 1), (0, 0, 0)):
            self.assertIsNone(contrast(decisions, y))
        self.assertEqual(contrast((0, 1, 1), y), 5.0)
        with self.assertRaises(ValueError):
            contrast((0, 1), y)

    def test_refused_environment_retains_maximal_loss(self) -> None:
        self.assertEqual(loss(None), 1.0)
        self.assertEqual(loss(0.5), 0.25)
        self.assertEqual(loss(4.0), 1.0)

    def test_substituted_and_duplicated_bookings_are_refused(self) -> None:
        expected = ("a", "b")
        validate_order(expected, expected)
        for wrong in (("b", "a"), ("a",), ("a", "a"), ("a", "c")):
            with self.assertRaises(ValueError):
                validate_order(expected, wrong)
        with self.assertRaises(ValueError):
            validate_order(("a", "a"), ("a", "a"))


if __name__ == "__main__":
    unittest.main()
