"""Sharpness, eligibility and consistency checks for retrospective bounds."""

import unittest
from fractions import Fraction

from science.causrca import Recording
from science.causrca_eval.opportunity import ceilings, conditional
from science.causrca_eval.triage_opportunity import audit
from science.causrca_eval.triage_plan import Fit, Prefix
from science.causrca_eval.triage_replay import Panel
from science.causrca_eval.triage_score import Cell, merit
from science.causrca_eval.triage_train import Case


class OpportunityTest(unittest.TestCase):
    """Distinguish unavailable hits, unreachable ranks and wrong promotions."""

    def test_count_recovered_leads_for_both_witnesses(self) -> None:
        cell = Cell(scenarios=1, gain=Fraction(1, 2), rate=Fraction(1))
        fit = Fit(graph=(cell, None), official=(None, None))
        initial = Prefix("a" * 64, ("x1", "x0"), frozenset({"x4"}))
        cases = tuple(
            Case(
                Recording(str(i), system, "one", i, "test"),
                initial,
                ("x0", "x1"),
                (),
            )
            for i, system in enumerate(
                ("coolant",) * 6 + ("hydraulics",) * 3 + ("probe",) * 5
            )
        )
        panel = Panel(cases, (("x0",),) * 14, fit)
        values = audit(panel, (("x0", "x4"),))
        self.assertEqual(values["all"]["sealed"], "3/4")
        full = values["all"]["full"]
        for witness in (full["selective_witness"], full["reorder_witness"]):
            self.assertEqual(witness["corrected"], "14")
            self.assertEqual(witness["regressed"], "0")
            self.assertEqual(witness["all3"], "1")
        self.assertEqual(full["official"]["coverage"], "0")
        with self.assertRaises(ValueError):
            audit(Panel(cases[:-1], panel.labels[:-1], fit), ())

    def test_ap_loss_sources(self) -> None:
        actual = ("a", "b", "c")
        initial = ("x", "y", "w", "a", "b")
        parents = frozenset({"x", "a", "c"})
        first, second = ceilings(
            actual, initial, parents, ("x", "a", "y", "w", "b")
        )
        self.assertEqual(merit(actual, first), Fraction(1, 3))
        self.assertEqual(merit(actual, second), Fraction(2, 3))
        self.assertEqual(ceilings(actual, (), parents, ()), ((), ()))
        with self.assertRaises(ValueError):
            ceilings(actual, initial, parents, initial)

    def test_symmetry_within_the_same_stratum(self) -> None:
        # Draw two from four. The first pair shares a stratum.
        half = Fraction(1, 2)
        self.assertEqual(
            conditional(
                (half,) * 4,
                (True, True, False, False),
                (1, 1),
                (Fraction(1), Fraction()),
            ),
            (half, half, Fraction(5, 6)),
        )
        self.assertEqual(
            conditional(
                (half,) * 4,
                (False, False, True, True),
                (1, 2),
                (Fraction(1), Fraction()),
            ),
            (half, Fraction(5, 6), Fraction(5, 6)),
        )

    def test_negative_reviews_are_not_silently_refunded(self) -> None:
        self.assertEqual(
            conditional(
                (Fraction(1), Fraction(1)),
                (True, True),
                (1, 2),
                (Fraction(-1), Fraction()),
            ),
            (Fraction(-1),) * 3,
        )
        with self.assertRaises(ValueError):
            conditional((Fraction(1),), (True,), (0,), (Fraction(),))


if __name__ == "__main__":
    _ = unittest.main()
