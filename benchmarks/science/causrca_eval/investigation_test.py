"""Regression cases for blinded retrospective differential diagnosis."""

import json
import unittest
from hashlib import sha256
from itertools import combinations, product

from science.causrca_eval.check_grades import assess, summarize
from science.causrca_eval.investigation import (
    diagnose,
    evaluate,
    freeze_pair,
    plan_check,
)
from science.causrca_eval.runner import decode_graph

_PREFIX = (
    b"time_s,node,value,type\n"
    b"0,v000,False,Binary\n0,v001,False,Binary\n"
    b"1,v001,True,Binary\n1,v000,True,Binary\n"
)


class DiagnosisTest(unittest.TestCase):
    def test_permuted_answers_never_bind_to_a_different_case(self) -> None:
        def reply(expert: bool, prefix: bytes, index: int = 0) -> bytes:
            return json.dumps(
                dict(
                    case=f"case{index:03}.csv",
                    expert=expert,
                    prefix_sha256=sha256(prefix).hexdigest(),
                    binding_sha256=sha256(
                        sha256(prefix).digest() + b'["v000"]'
                    ).hexdigest(),
                    response='["v000"]',
                )
            ).encode()

        left, right = reply(False, _PREFIX), reply(True, _PREFIX)
        pair = freeze_pair(2, 0, _PREFIX, left, right)
        self.assertEqual(pair.expert.ranking, ("x0",))
        other = _PREFIX.replace(b"1,v000", b"2,v000")
        for a, b in (
            (reply(False, other), right),
            (left, reply(True, other)),
            (reply(False, other), reply(True, other)),
            (reply(False, _PREFIX, 1), reply(True, _PREFIX, 1)),
            (right, left),
            (left.replace(b"v000", b"v001"), right.replace(b"v000", b"v001")),
            (b'["v000"]', b'["v000"]'),
        ):
            with self.subTest(a=a, b=b), self.assertRaises(ValueError):
                freeze_pair(2, 0, _PREFIX, a, b)

    def test_bad_rankings_or_label_columns_cannot_enter(self) -> None:
        for response in (b'["v000","v000"]', b'["cause"]', b'{"rank":1}'):
            with self.subTest(response=response), self.assertRaises(ValueError):
                diagnose(_PREFIX, response)
        with self.assertRaises(ValueError):
            diagnose(_PREFIX.replace(b"type", b"type,cause"), b'["v000"]')
        with self.assertRaises(ValueError):
            diagnose(_PREFIX.replace(b"v000", b"CBC_Closed"), b'["v000"]')
        with self.assertRaises(ValueError):
            diagnose(_PREFIX.replace(b"Binary", b"Alarm"), b'["v000"]')
        with self.assertRaises(ValueError):
            diagnose(_PREFIX + b"0,v000,True,Binary\n", b'["v000"]')

    def test_equal_publication_times_do_not_orient_a_mechanism(self) -> None:
        case = diagnose(_PREFIX, b'["v000","v001","v002"]')
        self.assertEqual(case.ranking, ("x0", "x1", "x2"))
        self.assertEqual(case.contrast, "tied_publications")
        self.assertEqual(case.leads[2].status, "unobserved")
        self.assertIsNone(case.effect)
        self.assertIn("assignment", case.obstruction)
        self.assertIn("x0", case.request)
        self.assertIn("x1", case.request)

    def test_publication_order_does_not_change_ranking_or_authorize_effect(
        self,
    ) -> None:
        prefix = _PREFIX.replace(b"1,v000", b"2,v000")
        case = diagnose(prefix, b'["v000","v001"]')
        self.assertEqual(case.contrast, "second_published_earlier")
        self.assertEqual(case.ranking, ("x0", "x1"))
        with self.assertRaises(ValueError):
            type(case).model_validate({**case.model_dump(), "effect": 1.0})

    def test_initial_state_and_repeat_are_not_a_change(self) -> None:
        prefix = _PREFIX.split(b"1,v001")[0] + b"1,v000,False,Binary\n"
        case = diagnose(prefix, b'["v000","v001"]')
        self.assertEqual(case.contrast, "insufficient_transitions")
        self.assertEqual(case.leads[0].status, "no_change")

    def test_abstention_stays_in_both_denominators(self) -> None:
        empty = diagnose(_PREFIX, b"[]")
        self.assertEqual(empty.contrast, "abstained")
        grades = evaluate(("x0",), empty.ranking, 3)
        self.assertFalse(
            grades.any_hit or grades.all_hit or grades.official_hit
        )
        self.assertIsNone(grades.ap)

    def test_any_and_all_and_official_hits_are_distinct(self) -> None:
        grades = evaluate(("x0", "x1"), ("x0", "x2", "x3", "x1"), 3)
        self.assertTrue(grades.any_hit)
        self.assertFalse(grades.all_hit)
        self.assertTrue(grades.official_hit)


_ALARMS = b"time_s,node,value,type\n0,v004,True,Alarm\n0,v006,True,Alarm\n"
_EDGES = (("x0", "x4"), ("x1", "x4"), ("x2", "x6"), ("x3", "x6"), ("x5", "x6"))


class CheckPlanTest(unittest.TestCase):
    def test_one_check_minimizes_the_larger_remaining_branch(self) -> None:
        plan = plan_check(_ALARMS, _EDGES)
        self.assertEqual(
            plan.rivals,
            tuple((a, b) for a in ("x0", "x1") for b in ("x2", "x3", "x5")),
        )
        self.assertEqual(plan.checks, ("x0", "x1"))
        self.assertEqual(plan.worst_remaining("x2"), 4)
        self.assertEqual(plan.worst_remaining("x0"), 3)
        self.assertEqual(plan.worst_remaining(None), 6)
        self.assertEqual(plan, plan_check(_ALARMS, _EDGES[::-1]))

    def test_shared_predecessor_preserves_a_joint_alternative(self) -> None:
        edges = (("x0", "x4"), ("x0", "x6"), ("x1", "x4"), ("x2", "x6"))
        plan = plan_check(_ALARMS, edges)
        self.assertEqual(plan.rivals, (("x0",), ("x1", "x2")))
        self.assertEqual(plan.checks, ("x0", "x1", "x2"))

    def test_unsupported_ambiguous_or_inactive_alarm_does_not_invent_a_check(
        self,
    ) -> None:
        for prefix, edges, reason in (
            (_ALARMS, _EDGES[:2], "uncovered_alarm"),
            (_ALARMS + b"0,v006,False,Alarm\n", _EDGES, "ambiguous_state"),
            (_ALARMS.replace(b"True", b"False"), _EDGES, "no_active_alarm"),
            (_ALARMS, (("x0", "x4"), ("x0", "x6")), "single_cover"),
        ):
            with self.subTest(reason=reason):
                plan = plan_check(prefix, edges)
                self.assertEqual(plan.status, reason)
                self.assertEqual(plan.checks, ())

    def test_graph_aliases_are_validated(self) -> None:
        self.assertEqual(decode_graph(b"v000,v004\n"), (("x0", "x4"),))
        for wire in (b"v000,v004,cause", b"CBC_Closed,v004", b"v100,v004", b""):
            with self.subTest(wire=wire), self.assertRaises(ValueError):
                decode_graph(wire)
        for edge in (("cause", "x4"), ("x0", "failure"), ("x99", "x99")):
            with self.subTest(edge=edge), self.assertRaises(ValueError):
                plan_check(_ALARMS, (*_EDGES, edge))

    def test_graph_multiplicity_is_audited_without_duplicate_evidence(
        self,
    ) -> None:
        baseline = plan_check(_ALARMS, _EDGES)
        raw = (*_EDGES, ("x0", "x4"), ("x4", "x4"), ("x0", "x0"))
        plan = plan_check(_ALARMS, raw)
        self.assertNotEqual(plan.graph_sha256, baseline.graph_sha256)
        self.assertEqual(plan.repeated_edges, 1)
        self.assertEqual(plan.self_loops, 2)
        self.assertEqual(plan.rivals, baseline.rivals)
        self.assertEqual(plan.checks, baseline.checks)
        self.assertEqual(
            plan_check(_ALARMS, (("x4", "x4"),)).status, "uncovered_alarm"
        )

    def test_oversized_explanation_is_withheld_and_later_state_resolves_tie(
        self,
    ) -> None:
        alarms = _ALARMS + b"0,v010,True,Alarm\n0,v012,True,Alarm\n"
        edges = (("x0", "x4"), ("x1", "x6"), ("x2", "x10"), ("x3", "x12"))
        self.assertEqual(plan_check(alarms, edges).status, "beyond_budget")
        revised = alarms + b"0,v012,False,Alarm\n1,v012,False,Alarm\n"
        self.assertEqual(
            plan_check(revised, edges).rivals, (("x0", "x1", "x2"),)
        )

    def test_minimality_against_cartesian_choices_for_every_small_graph(
        self,
    ) -> None:
        channels = ("x0", "x1", "x2")
        subsets = [s for n in range(4) for s in combinations(channels, n)]
        for groups in product(subsets, repeat=3):
            edges = tuple(
                (key, alarm)
                for alarm, nodes in zip(
                    ("x4", "x6", "x10"), groups, strict=True
                )
                for key in nodes
            )
            plan = plan_check(_ALARMS + b"0,v010,True,Alarm\n", edges)
            alternatives = {frozenset(c) for c in product(*groups)}
            minimal = {
                c for c in alternatives if not any(d < c for d in alternatives)
            }
            self.assertEqual(set(map(frozenset, plan.rivals)), minimal)
            broad = plan_check(
                _ALARMS + b"0,v010,True,Alarm\n", edges, include_redundant=True
            )
            self.assertEqual(broad.checks, plan.checks)
            universe = {key for key, _ in edges}
            self.assertEqual(
                broad.rivals,
                tuple(
                    subset
                    for subset in subsets
                    if universe.issuperset(subset)
                    and all(set(subset).intersection(group) for group in groups)
                ),
            )
            gains = {key: sum(key in c for c in minimal) for key in channels}
            best = min(max(n, len(minimal) - n) for n in gains.values())
            self.assertEqual(
                plan.checks,
                tuple(
                    key
                    for key, n in gains.items()
                    if max(n, len(minimal) - n) == best < len(minimal)
                ),
            )

    def test_private_grader_keeps_out_of_family_faults(self) -> None:
        plan = plan_check(_ALARMS, _EDGES)
        verified = assess(plan, ("x0", "x2"), "x0")
        self.assertEqual(verified.channel_recall, 1)
        self.assertTrue(verified.exact)
        self.assertEqual(verified.false_rivals, 2)
        refuted = assess(plan, ("x0", "x7"), "x0")
        self.assertEqual(refuted.channel_recall, 0.5)
        self.assertFalse(refuted.exact)
        self.assertEqual(refuted.false_rivals, 3)
        self.assertEqual(assess(plan, ("x0", "x7"), None).false_rivals, 6)
        self.assertEqual(assess(plan, ("x0", "x7"), "x7").false_rivals, 0)

    def test_exact_coverage_does_not_imply_unique_localization(self) -> None:
        plan = plan_check(_ALARMS, (("x0", "x4"), ("x1", "x4"), ("x2", "x6")))
        result = summarize(
            [
                assess(plan, ("x0", "x2"), None),
                assess(plan, ("x0", "x2"), "x0"),
                assess(plan, ("x0", "x7"), "x0"),
                assess(plan, ("x7",), "x7"),
            ]
        )
        self.assertEqual(result["inspections"], 3)
        self.assertEqual(result["exact"], 2)
        self.assertEqual(result["unique_correct"], 1)
        self.assertEqual(result["unique_wrong"], 1)
        self.assertEqual(result["empty"], 1)

    def test_sensitivity_retains_redundant_faults_and_the_same_inspection(
        self,
    ) -> None:
        graph = (("x0", "x4"), ("x1", "x4"), ("x2", "x6"))
        primary = plan_check(_ALARMS, graph)
        broad = plan_check(_ALARMS, graph, include_redundant=True)
        self.assertEqual(primary.rivals, (("x0", "x2"), ("x1", "x2")))
        self.assertEqual(
            broad.rivals,
            (("x0", "x2"), ("x1", "x2"), ("x0", "x1", "x2")),
        )
        self.assertEqual(primary.checks, broad.checks)
        answer = ("x0", "x1", "x2")
        self.assertFalse(assess(primary, answer, "x0").exact)
        retained = assess(broad, answer, "x0")
        self.assertTrue(retained.exact)
        self.assertEqual(retained.false_rivals, 1)

    def test_sensitivity_does_not_spend_an_unused_check(self) -> None:
        graph = (("x0", "x4"), ("x0", "x6"), ("x1", "x4"), ("x3", "x10"))
        broad = plan_check(_ALARMS, graph, include_redundant=True)
        self.assertEqual(broad.rivals, (("x0",), ("x0", "x1")))
        self.assertEqual(broad.checks, ())
        self.assertEqual(broad.status, "unresolved")


if __name__ == "__main__":
    unittest.main()
