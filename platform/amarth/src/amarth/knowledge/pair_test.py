"""Behavioral checks for finite-horizon, target-specific acquisition."""

import unittest
from dataclasses import replace
from fractions import Fraction
from itertools import permutations

from amarth.knowledge.acquisition import Offer, Problem, evaluate
from amarth.knowledge.pair import immediate, plan

_ZERO = Fraction()
_ONE = Fraction(1)
_PRICE = Fraction(1, 100)
_QUARTER = Fraction(1, 4)
_A = Offer("asset", ("identity",), _PRICE, (_ZERO, _ZERO, _ONE, _ONE))
_M = Offer("mechanism", ("registry",), _PRICE, (_ZERO, _ONE, _ZERO, _ONE))
_LINK = Problem(
    (_QUARTER,) * 4, (1, 0, 0, 1), (_M, _A), 2 * _PRICE, ("initial",)
)


class PairTest(unittest.TestCase):
    """Check gains against closed forms, including noninformative first steps."""

    def test_complementary_evidence_and_permutation(self) -> None:
        for offers in permutations((_M, _A)):
            problem = replace(_LINK, offers=offers)
            for penalty, risk in ((None, Fraction(1, 2)), (_QUARTER, _QUARTER)):
                self.assertIsNone(
                    immediate(problem, (), abstention=penalty).next_key
                )
                decision = plan(problem, (), abstention=penalty)
                self.assertEqual(decision.review.next_key, "asset")
                self.assertEqual(
                    (decision.after_no, decision.after_yes), ("mechanism",) * 2
                )
                self.assertEqual(decision.expected_count, 2)
                self.assertEqual(decision.review.net, risk - 2 * _PRICE)
                for answer in (True, False):
                    for other in (True, False):
                        end = (("asset", answer), ("mechanism", other))
                        terminal = plan(problem, end, abstention=penalty)
                        self.assertEqual(
                            terminal.review.probabilities[int(answer == other)],
                            1,
                        )
                        self.assertEqual(terminal.review.spent, 2 * _PRICE)
                        self.assertIsNone(terminal.review.next_key)

    def test_pay_only_on_the_relevant_branch(self) -> None:
        problem = replace(_LINK, targets=(0, 0, 0, 1))
        branch = plan(problem, (), abstention=_QUARTER)
        self.assertEqual(branch.expected_count, Fraction(3, 2))
        self.assertEqual(branch.review.net, _QUARTER - Fraction(3, 200))
        self.assertIsNone(branch.after_no)
        self.assertEqual(branch.after_yes, "mechanism")
        self.assertIsNone(
            plan(
                problem, (("asset", False),), abstention=_QUARTER
            ).review.next_key
        )

    def test_no_promise_when_lineage_or_budget_blocks_the_pair(self) -> None:
        shared = replace(_M, lineage=_A.lineage)
        for problem in (
            replace(_LINK, budget=_PRICE),
            replace(_LINK, offers=(_A, shared)),
        ):
            self.assertIsNone(
                plan(problem, (), abstention=None).review.next_key
            )
        with self.assertRaises(ValueError):
            _ = plan(
                _LINK, (("asset", False), ("asset", True)), abstention=None
            )

    def test_information_need_not_change_a_decision(self) -> None:
        question = replace(_M, positive=(Fraction(2, 5), Fraction(3, 5)))
        problem = Problem(
            (Fraction(1, 2),) * 2, (0, 1), (question,), _PRICE, ("raw",)
        )
        self.assertEqual(
            plan(problem, (), abstention=None).review, evaluate(problem)
        )
        self.assertIsNone(
            plan(problem, (), abstention=_QUARTER).review.next_key
        )
        for penalty in (_ZERO, Fraction(-1), Fraction(3, 2)):
            with self.assertRaises(ValueError):
                _ = plan(problem, (), abstention=penalty)

    def test_impossible_answers_and_capacity(self) -> None:
        constant = replace(_A, positive=(_ONE,) * 4)
        problem = replace(_LINK, offers=(constant, _M))
        self.assertIsNone(plan(problem, (), abstention=None).review.next_key)
        with self.assertRaises(ValueError):
            _ = plan(problem, (("asset", False),), abstention=_QUARTER)
        offers = tuple(
            replace(_M, key=f"q{i}", positive=(_ZERO,) * 8) for i in range(100)
        )
        large = Problem(
            (Fraction(1, 8),) * 8, (0, 1) * 4, offers, _PRICE, ("raw",)
        )
        with self.assertRaises(ValueError):
            _ = plan(large, (), abstention=_QUARTER)


if __name__ == "__main__":
    _ = unittest.main()
