"""Regression cases for blinded retrospective differential diagnosis."""

import unittest

from science.causrca_eval.investigation import diagnose, evaluate

_PREFIX = (
    b"time_s,node,value,type\n"
    b"0,v000,False,Binary\n0,v001,False,Binary\n"
    b"1,v001,True,Binary\n1,v000,True,Binary\n"
)


class DiagnosisTest(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
