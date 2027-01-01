"""Check the boundary between exact causal advice and priced forecasts."""

import unittest
from dataclasses import replace
from fractions import Fraction

from amarth.knowledge.identification import advise
from amarth.knowledge.projection import (
    Calibration,
    Direction,
    Mass,
    project,
)
from amarth.knowledge.records import Scope, parse
from amarth.knowledge.reuse import Question

_QUESTION = Question(
    names=("x", "m", "y"),
    matrix=((0, -1, 0), (-1, 0, -1), (0, -1, 0)),
    scope=Scope(target="lab", origin="plant", profile="pump"),
    prices=(("x", "m", 1),),
    budget=1,
)
_ROW = b"1\tclaim\tput\tedge\tx\tm\tlab\tpos\t1\t9\tlog\n"
_ROWS = parse(_ROW)
_MASS = (
    Mass((("x", "m"), ("m", "y")), Fraction(1, 2)),
    Mass((("m", "x"), ("m", "y")), Fraction(1, 4)),
    Mass((("m", "x"), ("y", "m")), Fraction(1, 4)),
)
_DIRECTION = Direction(
    key="order",
    pair=("x", "m"),
    lineage=("audit",),
    sensitivity=Fraction(3, 4),
    specificity=Fraction(3, 4),
)
_PROFILE = Calibration(
    question=_QUESTION,
    rows=(),
    pins=(),
    origins=("reference",),
    masses=_MASS,
    directions=(_DIRECTION,),
    unit=Fraction(1, 100),
    applicable=True,
    independent=True,
)


class ProjectionTest(unittest.TestCase):
    """Keep the original graph assumptions and objections authoritative."""

    def test_forecast_does_not_identify_the_effect(self) -> None:
        result = project(_QUESTION, (), (), _PROFILE)
        self.assertEqual(result.certificate, advise(_QUESTION, (), ()))
        self.assertEqual(result.certificate.conditional.state, "open")
        self.assertIsNone(result.certificate.conditional.adjustment)
        if result.review is None:
            self.fail("Missing reachability forecast")
        self.assertEqual(result.review.probabilities, (Fraction(1, 2),) * 2)
        self.assertEqual(result.review.next_key, "order")

    def test_current_objection_is_not_a_free_review(self) -> None:
        profile = replace(_PROFILE, rows=_ROWS)
        result = project(_QUESTION, _ROWS, (), profile)
        self.assertEqual(result.certificate, advise(_QUESTION, _ROWS, ()))
        self.assertIsNone(result.certificate.conditional.cost)
        self.assertIsNone(result.review)

    def test_confirmed_direction_keeps_only_the_exact_certificate(self) -> None:
        profile = replace(
            _PROFILE,
            rows=_ROWS,
            pins=_ROWS,
            masses=(replace(_MASS[0], weight=Fraction(1)),),
        )
        result = project(_QUESTION, _ROWS, _ROWS, profile)
        self.assertEqual(result.certificate.conditional.adjustment, ())
        self.assertIsNone(result.review)

    def test_conflict_cannot_fall_back_to_the_unrestricted_class(self) -> None:
        conflict = parse(
            _ROW + _ROW.replace(b"claim", b"other").replace(b"pos", b"neg")
        )
        profile = replace(_PROFILE, rows=conflict, pins=_ROWS)
        result = project(_QUESTION, conflict, _ROWS, profile)
        self.assertTrue(result.certificate.initial.contested)
        self.assertIsNone(result.review)

    def test_calibration_scope_must_match_the_entire_cut(self) -> None:
        other = _QUESTION.scope.model_copy(update={"target": "other"})
        for profile in (
            replace(_PROFILE, question=replace(_QUESTION, scope=other)),
            replace(_PROFILE, question=replace(_QUESTION, budget=0)),
            replace(_PROFILE, pins=_ROWS),
            replace(_PROFILE, applicable=False),
            replace(_PROFILE, independent=False),
            replace(_PROFILE, origins=()),
        ):
            with self.assertRaises(ValueError):
                project(_QUESTION, (), (), profile)
        changed = parse(_ROW.replace(b"1\tclaim", b"2\tclaim"))
        with self.assertRaises(ValueError):
            project(_QUESTION, changed, (), replace(_PROFILE, rows=_ROWS))

    def test_prior_cannot_erase_or_duplicate_a_graph(self) -> None:
        for masses in (
            _MASS[:-1],
            (_MASS[0], _MASS[1], _MASS[1]),
            (_MASS[0], _MASS[1], replace(_MASS[2], weight=Fraction(0))),
        ):
            with self.assertRaises(ValueError):
                project(_QUESTION, (), (), replace(_PROFILE, masses=masses))

    def test_direction_profile_cannot_change_the_menu_or_reuse_sources(
        self,
    ) -> None:
        for direction in (
            replace(_DIRECTION, pair=("m", "x")),
            replace(_DIRECTION, lineage=()),
            replace(_DIRECTION, lineage=("reference",)),
            replace(_DIRECTION, lineage=("audit", "audit")),
            replace(_DIRECTION, sensitivity=Fraction(2)),
        ):
            with self.assertRaises(ValueError):
                project(
                    _QUESTION,
                    (),
                    (),
                    replace(_PROFILE, directions=(direction,)),
                )
        with self.assertRaises(ValueError):
            project(
                _QUESTION,
                _ROWS,
                (),
                replace(_PROFILE, rows=_ROWS, origins=("log",)),
            )


if __name__ == "__main__":
    unittest.main()
