"""Independent class, adjustment and refusal controls for the study adapter."""

import unittest
from itertools import permutations

from amarth.knowledge.records import Scope, parse
from amarth.knowledge.reuse import Decision, Question, Review, project

_PATH = ((0, -1, 0), (-1, 0, -1), (0, -1, 0))
_NAMES = ("x", "m", "y")
_EDGE = b"1\ta\tput\tedge\tx\tm\tlab\tpos\t1\t101\treview\n"
_LINK = b"1\tb\tput\trelation\tlab\tline\tpump\tpos\t1\t101\tasset\n"
_STABLE = b"1\tc\tput\tinvariant\tlab\tline\tm\tpos\t1\t101\tassay\n"
_RIVAL = b"1\td\tput\tcandidate\tm\tx\tlab\tpos\t1\t101\tproposal\n"
_DENY = b"1\te\tput\tedge\tx\tm\tlab\tneg\t1\t101\tchallenge\n"
_PRICES = (("x", "m", 2), ("m", "y", 1))
_BASE = _EDGE + _LINK + _STABLE


def _query(data: bytes, pins: bytes = _BASE, budget: int = 2) -> Decision:
    return project(
        _NAMES, _PATH, "line", "lab", "pump", data, pins, _PRICES, budget
    )


class ReuseTest(unittest.TestCase):
    """A trusted direction may narrow a class conditionally, never certify it."""

    def test_refresh_requires_all_current_members_and_new_pins(self) -> None:
        question = Question(
            _NAMES,
            _PATH,
            Scope(target="line", origin="lab", profile="pump"),
            _PRICES,
            2,
        )
        session = Review()
        pins = parse(_BASE)
        self.assertFalse(session.refresh(question, pins, pins)[1])
        self.assertTrue(session.refresh(question, pins, pins)[1])
        for rows, manifest in (
            (pins, ()),
            (parse(_BASE + _DENY), pins),
            ((), pins),
        ):
            result, reused = session.refresh(question, rows, manifest)
            self.assertFalse(reused)
            self.assertIsNone(result.adjustment)
        session.clear()
        self.assertFalse(session.refresh(question, (), pins)[1])

    def test_graph_and_scope_need_separate_complete_pins(self) -> None:
        for missing in (_EDGE, _LINK, _STABLE):
            for rows, pins in (
                (_BASE.replace(missing, b""), _BASE),
                (_BASE, _BASE.replace(missing, b"")),
                (_BASE.replace(b"pump", b"valve"), _BASE),
            ):
                answer = _query(rows, pins)
                self.assertEqual(len(answer.plan.graphs), 3)
                self.assertIsNone(answer.adjustment)
                self.assertEqual(answer.next_checks, (("m", "y"),))
        self.assertEqual(_query(b"", budget=0).next_checks, ())

    def test_uncertainty_propagation_is_not_factual_promotion(self) -> None:
        answer = _query(_BASE + _RIVAL)
        self.assertEqual(len(answer.plan.graphs), 1)
        self.assertEqual(answer.adjustment, ())
        self.assertEqual(answer.forced, (("m", "y"), ("x", "m")))
        self.assertEqual(answer.premises, (("x", "m"),))
        self.assertEqual(answer.next_checks, ())
        self.assertEqual(answer.plan.graphs[0].status, "assumed")
        self.assertEqual(answer.competitors, ("d",))
        self.assertEqual(len(answer.unrestricted), 3)

    def test_challenges_include_unreviewed_opposition(self) -> None:
        for row in (_EDGE, _LINK, _STABLE):
            challenge = row.replace(b"\tpos\t", b"\tneg\t").split(b"\t", 2)[2]
            answer = _query(_BASE + b"1\te\t" + challenge)
            self.assertTrue(answer.contested)
            self.assertEqual(len(answer.plan.graphs), 3)
            self.assertFalse(answer.forced)
        self.assertIsNone(_query(_BASE + _DENY).adjustment)

    def test_indirect_incompatibility_never_leaves_an_empty_class(self) -> None:
        other = b"1\tf\tput\tedge\ty\tm\tline\tpos\t1\t101\tother\n"
        answer = _query(_BASE + other, _BASE + other)
        self.assertTrue(answer.contested)
        self.assertIsNone(answer.adjustment)
        self.assertFalse(answer.forced)

    def test_local_challenges_apply_to_premises_and_their_implications(
        self,
    ) -> None:
        for arrow in (b"x\tm", b"m\ty"):
            for pair, sign in ((arrow, b"neg"), (arrow[::-1], b"pos")):
                objection = (
                    b"1\tf\tput\tedge\t"
                    + pair
                    + b"\tline\t"
                    + sign
                    + b"\t1\t101\tlocal\n"
                )
                answer = _query(_BASE + objection)
                self.assertTrue(answer.contested)
                self.assertIsNone(answer.adjustment)
                self.assertEqual(len(answer.plan.graphs), 3)

    def test_source_pins_do_not_follow_substitution_or_revision(self) -> None:
        for updated in (
            _BASE.replace(b"review", b"other"),
            _BASE.replace(b"1\ta", b"2\ta", 1),
        ):
            self.assertIsNone(_query(updated).adjustment)

    def test_personalized_panel_and_permutation_invariance(self) -> None:
        local = b"1\ta\tput\tedge\tm\ty\tline\tpos\t1\t101\tstudy\n"
        answer = _query(local, local)
        self.assertEqual(len(answer.plan.graphs), 2)
        self.assertIsNone(answer.adjustment)
        self.assertEqual(answer.next_checks, (("x", "m"),))
        self.assertFalse(_query(local, local, 1).next_checks)
        for order in permutations(range(3)):
            matrix = tuple(tuple(_PATH[i][j] for j in order) for i in order)
            names = tuple(_NAMES[i] for i in order)
            self.assertEqual(
                project(
                    names,
                    matrix,
                    "line",
                    "lab",
                    "pump",
                    _BASE,
                    _BASE,
                    _PRICES,
                    2,
                ).forced,
                (("m", "y"), ("x", "m")),
            )

    def test_reject_pag_duplicate_and_ambiguous_frames(self) -> None:
        for data in (_BASE + _LINK, _BASE[:-1], _BASE.replace(b"pos", b"yes")):
            with self.assertRaises(ValueError):
                _query(data)
        for matrix in (
            ((0, -1, 0), (1, 0, -1), (0, -1, 0)),
            ((0, 2, 0), (2, 0, -1), (0, -1, 0)),
            ((0, -1, 1), (1, 0, -1), (-1, 1, 0)),
            ((0, -1, -1), (-1, 0, -1), (-1, -1, 0)),
        ):
            with self.assertRaises(ValueError):
                project(
                    _NAMES, matrix, "line", "lab", "pump", b"", b"", _PRICES, 2
                )


if __name__ == "__main__":
    unittest.main()
