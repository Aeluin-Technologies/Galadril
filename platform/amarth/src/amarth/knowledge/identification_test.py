"""Exercise conditional review planning without acquiring a direction."""

import unittest
from dataclasses import replace
from itertools import permutations

from amarth.knowledge.identification import advise
from amarth.knowledge.records import Scope, parse
from amarth.knowledge.reuse import Question

_CHAIN = Question(
    ("x", "m", "y"),
    ((0, -1, 0), (-1, 0, -1), (0, -1, 0)),
    Scope(target="line", origin="lab", profile="pump"),
    (("x", "m", 2), ("m", "y", 1)),
    2,
)
_FORWARD = b"1\ta\tput\tedge\tx\tm\tline\tpos\t1\t51\treview\n"
_REVERSE = b"1\tb\tput\tedge\tm\tx\tline\tpos\t1\t51\treview\n"


class IdentificationTest(unittest.TestCase):
    """The goal is a common adjustment or a documented structural refusal."""

    def test_budget_aims_at_effect_instead_of_graph_count(self) -> None:
        for prices in permutations(_CHAIN.prices):
            question = replace(_CHAIN, prices=prices)
            result = advise(question, (), ())
            self.assertEqual(result.initial, question.evaluate((), ()))
            self.assertEqual(result.initial.next_checks, (("m", "y"),))
            self.assertEqual(result.conditional.first, (("x", "m"),))
            self.assertEqual(result.conditional.cost, 2)
            self.assertEqual(result.conditional.state, "open")
            self.assertEqual(result.without_premises, result.conditional)
            self.assertIsNone(result.initial.adjustment)
            short = advise(replace(question, budget=1), (), ())
            self.assertEqual(short.conditional.cost, 2)
            self.assertEqual(short.conditional.first, ())

    def test_unavailable_review_is_not_an_affordable_partial_answer(
        self,
    ) -> None:
        result = advise(replace(_CHAIN, prices=(("m", "y", 1),)), (), ())
        self.assertIsNone(result.conditional.cost)
        self.assertEqual(result.conditional.first, ())
        self.assertEqual(result.conditional.state, "open")

    def test_fresh_reviews_preserve_adjustment_refusal_and_withdrawal(
        self,
    ) -> None:
        yes, no = parse(_FORWARD), parse(_REVERSE)
        initial = advise(_CHAIN, yes, ())
        self.assertEqual(initial.conditional.state, "open")
        confirmed = advise(_CHAIN, yes, yes)
        self.assertEqual(confirmed.conditional.state, "adjustable")
        self.assertEqual(confirmed.conditional.adjustment, ())
        self.assertEqual(confirmed.conditional.first, ())
        self.assertEqual(confirmed.without_premises, initial.conditional)
        refusal = advise(_CHAIN, no, no)
        self.assertEqual(refusal.conditional.state, "refusal")
        self.assertEqual(refusal.conditional.cost, 0)
        self.assertEqual(len(refusal.initial.plan.graphs), 2)
        self.assertIsNone(refusal.conditional.adjustment)
        self.assertEqual(
            advise(_CHAIN, (), yes).conditional,
            advise(_CHAIN, (), ()).conditional,
        )

    def test_unreviewed_opposition_can_block_a_future_branch(self) -> None:
        for record in (
            _FORWARD,
            _FORWARD.replace(b"pos", b"neg"),
            _FORWARD.replace(b"\tx\tm\t", b"\tm\ty\t").replace(b"pos", b"neg"),
        ):
            rows = parse(record)
            blocked = advise(_CHAIN, rows, ())
            self.assertFalse(blocked.initial.contested)
            self.assertEqual(blocked.conditional.state, "open")
            self.assertIsNone(blocked.conditional.cost)
            self.assertEqual(blocked.conditional.first, ())

    def test_contested_input_has_no_recommendation(self) -> None:
        rows = parse(_FORWARD + _REVERSE)
        answer = advise(_CHAIN, rows, rows)
        self.assertTrue(answer.initial.contested)
        self.assertEqual(answer.conditional.state, "contested")
        self.assertIsNone(answer.conditional.cost)
        self.assertIsNone(answer.conditional.adjustment)
        self.assertEqual(answer.conditional.first, ())
        self.assertEqual(answer.without_premises, answer.conditional)

    def test_decline_unsupported_review_contracts(self) -> None:
        for q in (
            replace(_CHAIN, budget=True),
            replace(_CHAIN, prices=(("x", "m", True),)),
            replace(_CHAIN, prices=(("x", "y", 1),)),
            replace(_CHAIN, prices=(("x", "m", 1), ("m", "x", 2))),
            replace(_CHAIN, prices=(("x", "m", 0),)),
            replace(_CHAIN, prices=(("x", "unknown", 1),)),
        ):
            with self.assertRaises(ValueError):
                advise(q, (), ())


if __name__ == "__main__":
    unittest.main()
