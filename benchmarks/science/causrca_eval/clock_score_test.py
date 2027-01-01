"""Grading contracts for list changes and competing recovered rivals."""

import unittest

from amarth.knowledge.chronology import inspect

from science.causrca_eval.clock_score import contrast, support_counts
from science.causrca_eval.clock_view import Pair


class ScoreTest(unittest.TestCase):
    """Distinguish a recovered candidate from an improved diagnosis."""

    def test_candidate_recovery_can_hurt_the_lead(self) -> None:
        plan = inspect(
            ("a",),
            (
                (0, "a", False),
                (1, "b", False),
                (2, "c", False),
                (3, "d", True),
                (3, "b", False),
                (4, "c", False),
                (4, "e", False),
            ),
        )
        second = ("c", "b", "a")
        pair = Pair("a" * 64, "b" * 64, plan, second, *plan.complete(second))
        counts = support_counts((pair,), (("b", "z", "e"),))
        self.assertEqual(counts["tied"], 1)
        self.assertEqual(counts["later"], 0)
        self.assertEqual(counts["no_prior"], 1)
        self.assertEqual(counts["unseen"], 1)
        self.assertEqual(counts["extra_non_target"], 1)
        loss = contrast((("a",),), (plan.initial,), (pair.stable,))
        self.assertEqual(loss["regressed"], "1")
        self.assertEqual(loss["ap_down"], "1")
        self.assertEqual(loss["map3"], "1/3")
        self.assertEqual(loss["complete_support"], "1")

    def test_withdrawals_and_new_leads(self) -> None:
        values = contrast((("x",), ("y",)), ((), ("x",)), (("x",), ()))
        self.assertEqual(values["corrected"], "0")
        self.assertEqual(values["coverage"], "1/2")
        self.assertEqual(values["ap_up"], "1")
        self.assertEqual(values["map3"], "1/2")
        with self.assertRaises(ValueError):
            contrast((("x",),), ((),), ())


if __name__ == "__main__":
    _ = unittest.main()
