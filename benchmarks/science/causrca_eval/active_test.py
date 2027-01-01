"""Small exact controls for the blinded binary inspection comparison."""

import unittest
from fractions import Fraction

from science.causrca_eval.active import plan
from science.causrca_eval.active_grade import summarize


class BinaryInspectionTest(unittest.TestCase):
    def test_informative_member_beats_universal_lead(self) -> None:
        """A single discriminating channel resolves either supported mechanism."""
        table = plan((("a",), ("a", "b")), "a")
        self.assertEqual(table.active, "b")
        self.assertEqual(table.prior, (Fraction(1, 3),) * 3)
        self.assertEqual(
            table.branches["b"][1],
            (Fraction(2, 15), Fraction(8, 15), Fraction(1, 3)),
        )
        result = summarize([(table, ("a", "b"))], Fraction(4, 5))
        self.assertAlmostEqual(result["active"].brier, 38 / 75)
        self.assertAlmostEqual(result["active"].net_loss, 38 / 75 + 0.01)
        self.assertAlmostEqual(result["active"].correct, 0.8)
        self.assertAlmostEqual(result["active"].wrong, 0.2)
        self.assertAlmostEqual(result["uniform"].correct, 0.4)
        self.assertAlmostEqual(result["uniform"].checks, 1)
        self.assertAlmostEqual(result["challenge"].abstained, 1)
        self.assertAlmostEqual(result["prior"].brier, 2 / 3)
        self.assertAlmostEqual(result["active"].ece, 4 / 15)
        stress = summarize([(table, ("a", "b"))], Fraction(1, 2))
        self.assertAlmostEqual(stress["active"].brier, 56 / 75)

    def test_no_named_answer_with_three_alternatives(self) -> None:
        """One noisy reading cannot overcome two other sets and OTHER."""
        sample = plan((("a",), ("b",), ("c",)), "b")
        for value in summarize([(sample, ("b",))], Fraction(4, 5)).values():
            self.assertEqual(value.abstained, 1)
            self.assertEqual(value.empty, 0)
            self.assertEqual(sum(b.mass for b in value.bins), 1)
            self.assertEqual(value.broad, 1)

    def test_omitted_truth_uses_actual_membership(self) -> None:
        """OTHER does not supply the grading likelihood or a named success."""
        table = plan((("a",),), "a")
        for actual, wrong in ((("a", "z"), 0.8), (("z",), 0.2)):
            result = summarize([(table, actual)], Fraction(4, 5))
            self.assertAlmostEqual(result["active"].wrong, wrong)
            self.assertAlmostEqual(result["active"].correct, 0)
            self.assertAlmostEqual(result["active"].supported, 0)

    def test_changed_mistake_is_not_an_additional_error(self) -> None:
        """Both questions can be wrong for different reasons on an omitted truth."""
        pair = plan((("a",), ("b",)), "b")
        result = summarize([(pair, ("a", "b"))], Fraction(1))
        changes = result["challenge"].active_comparison
        self.assertEqual(changes["wrong_to_other_wrong"], 1)
        self.assertEqual(changes["new_wrong"], 0)

    def test_no_candidate_or_equal_gain(self) -> None:
        """Keep refusals, use lexical tie ordering, and reject stray channels."""
        empty = plan((), None)
        self.assertIsNone(empty.active)
        for metrics in summarize([(empty, ("z",))], Fraction(4, 5)).values():
            self.assertEqual(metrics.empty, 1)
            self.assertEqual(metrics.bins[9].mass, 1)
            self.assertEqual(metrics.bins[9].correct_mass, 1)
            self.assertEqual(metrics.checks, 0)
            self.assertEqual(metrics.abstained, 1)
            self.assertEqual(metrics.brier, 0)
        self.assertEqual(plan((("a",), ("b",)), "b").active, "a")
        with self.assertRaises(ValueError):
            plan((("a",),), "z")


if __name__ == "__main__":
    unittest.main()
