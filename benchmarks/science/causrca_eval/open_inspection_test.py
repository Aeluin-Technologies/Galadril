"""Finite counterexamples independent of the industry replay and its grader."""

import unittest
from itertools import product

from science.causrca_eval.investigation import plan_check
from science.causrca_eval.open_cases import encode, freeze
from science.causrca_eval.open_inspection import (
    FollowUp,
    MembershipSource,
    Outside,
    Readings,
    challenge,
    inspect,
    membership_source,
)

_SINGLE = (("a",),)
_JOINT = (("a",), ("b",), ("a", "b"))
_POSITIVE = Readings(True, False, True)


class InspectionTest(unittest.TestCase):
    def test_closed_singleton_without_decisive_readings_is_prior_only(
        self,
    ) -> None:
        for panel in (
            Readings(None, None, None),
            Readings(False, None, None),
            Readings(True, False, None),
        ):
            with self.subTest(panel=panel):
                result = inspect(_SINGLE, "a", panel, open_world=False)
                self.assertIs(result.membership, True)
                self.assertIsNone(result.review)
                self.assertEqual(result.follow_up, FollowUp.RECHECK)
                self.assertEqual(
                    membership_source(_SINGLE, "a", panel, open_world=False),
                    MembershipSource.PRIOR_ONLY,
                )
                self.assertEqual(
                    membership_source(_SINGLE, "a", panel, open_world=True),
                    MembershipSource.UNDETERMINED,
                )

    def test_attribution_against_independent_answer_and_prior_truth_tables(
        self,
    ) -> None:
        for values in product((False, True, None), repeat=3):
            panel = Readings(*values)
            decisive = values.count(True) >= 2 or values.count(False) >= 2
            for family, prior in (
                (_SINGLE, True),
                ((("b",),), False),
                (_JOINT, None),
            ):
                for open_world in (False, True):
                    if open_world or prior is None:
                        expected = (
                            MembershipSource.INSPECTION
                            if decisive
                            else MembershipSource.UNDETERMINED
                        )
                    elif values.count(not prior) >= 2:
                        expected = MembershipSource.UNDETERMINED
                    elif decisive:
                        expected = MembershipSource.CORROBORATED
                    else:
                        expected = MembershipSource.PRIOR_ONLY
                    with self.subTest(
                        panel=panel, prior=prior, open_world=open_world
                    ):
                        self.assertEqual(
                            membership_source(
                                family, "a", panel, open_world=open_world
                            ),
                            expected,
                        )

    def test_incomplete_family_makes_perfect_feedback_misleading(self) -> None:
        closed = inspect(_JOINT[:2], "a", _POSITIVE, open_world=False)
        self.assertEqual(closed.named, _SINGLE)
        self.assertEqual(closed.outside, ())
        broad = inspect(_JOINT, "a", _POSITIVE, open_world=True)
        self.assertEqual(broad.named, (("a",), ("a", "b")))
        self.assertEqual(broad.outside, (Outside.WITH_CHANNEL,))
        self.assertIs(broad.membership, True)
        self.assertIsNone(broad.review)
        self.assertEqual(broad.follow_up, FollowUp.DISTINGUISH)

    def test_singleton_can_be_a_lead_with_an_unobserved_cofault(self) -> None:
        result = inspect(_SINGLE, "a", _POSITIVE, open_world=True)
        self.assertEqual(result.review, "a")
        self.assertEqual(result.outside, (Outside.WITH_CHANNEL,))
        self.assertEqual(result.follow_up, FollowUp.VERIFY_SCOPE)
        combined = inspect((("a", "b"),), "a", _POSITIVE, open_world=True)
        self.assertIsNone(combined.review)
        self.assertEqual(combined.follow_up, FollowUp.DISTINGUISH)

    def test_unmodeled_rival_prevents_a_prior_from_imputing_an_answer(
        self,
    ) -> None:
        for panel in (
            Readings(True, None, None),
            Readings(None, False, None),
            Readings(True, False, None),
            Readings(None, None, None),
        ):
            result = inspect(_SINGLE, "a", panel, open_world=True)
            self.assertIsNone(result.membership)
            self.assertEqual(
                set(result.outside),
                {Outside.WITH_CHANNEL, Outside.WITHOUT_CHANNEL},
            )
            self.assertEqual(result.named, _SINGLE)
            self.assertIsNone(result.review)
            self.assertEqual(result.follow_up, FollowUp.RECHECK)

    def test_missing_parent_and_refuted_singleton_request_a_graph_audit(
        self,
    ) -> None:
        missing = inspect((), None, Readings(None, None, None), open_world=True)
        self.assertEqual(missing.outside, (Outside.UNSPECIFIED,))
        refuted = inspect(
            _SINGLE, "a", Readings(False, False, True), open_world=True
        )
        self.assertEqual(refuted.outside, (Outside.WITHOUT_CHANNEL,))
        self.assertIs(refuted.membership, False)
        for result in (missing, refuted):
            self.assertEqual(result.named, ())
            self.assertIsNone(result.review)
            self.assertEqual(result.follow_up, FollowUp.AUDIT_GRAPH)

    def test_no_reading_can_attach_to_an_unsupported_question(
        self,
    ) -> None:
        with self.assertRaises(ValueError):
            inspect((), None, _POSITIVE, open_world=True)

    def test_frozen_query_then_lexicographic_challenge(self) -> None:
        self.assertEqual(challenge(_JOINT, ("b",)), "b")
        self.assertEqual(challenge(_JOINT[::-1], ()), "a")
        self.assertIsNone(challenge((), ()))
        with self.assertRaises(ValueError):
            challenge(_JOINT, ("z",))

    def test_finite_oracle_for_every_error_and_missing_pattern(self) -> None:
        for values in product((False, True, None), repeat=3):
            panel = Readings(*values)
            result = inspect(_JOINT, "a", panel, open_world=True)
            possible: set[bool] = set()
            for truth in (True, False):
                for failed_slot in (None, 0, 1, 2):
                    generated = tuple(
                        None if v is None else truth != (i == failed_slot)
                        for i, v in enumerate(values)
                    )
                    if generated == values:
                        possible.add(truth)
            self.assertTrue(possible)
            self.assertEqual(
                result.named,
                tuple(fault for fault in _JOINT if ("a" in fault) in possible),
            )
            self.assertEqual(len(result.outside), len(possible))
            self.assertIs(
                result.membership,
                next(iter(possible)) if len(possible) == 1 else None,
            )

    def test_two_inversions_break_the_guarantee(self) -> None:
        truth = ("b",)
        result = inspect(
            _JOINT, "a", Readings(True, True, False), open_world=True
        )
        self.assertNotIn(truth, result.named)
        self.assertIs(result.membership, True)
        self.assertNotIn("a", truth)

    def test_every_reading_is_frozen_and_mixed_cuts_fail(self) -> None:
        prefix = b"time_s,node,value,type\n0,v004,True,Alarm\n"
        graph = (("x0", "x4"), ("x1", "x4"))
        minimal = plan_check(prefix, graph)
        broad = plan_check(prefix, graph, include_redundant=True)
        trial = freeze(minimal, broad)
        self.assertEqual(len(trial.responses), 27)
        self.assertEqual(
            {tuple(response.readings) for response in trial.responses},
            set(product((False, True, None), repeat=3)),
        )
        self.assertEqual(encode(trial), encode(freeze(minimal, broad)))
        self.assertEqual(encode(trial).count(b"\n"), 1)
        for swapped in (
            plan_check(prefix.replace(b"0,v", b"1,v"), graph),
            plan_check(prefix, (*graph, ("x2", "x4"))),
        ):
            with self.assertRaises(ValueError):
                freeze(minimal, swapped)

    def test_single_false_reading_cannot_corroborate_a_wrong_review_lead(
        self,
    ) -> None:
        result = inspect(
            _SINGLE, "a", Readings(True, None, None), open_world=False
        )
        self.assertIsNone(result.review)
        self.assertEqual(result.follow_up, FollowUp.RECHECK)


if __name__ == "__main__":
    unittest.main()
