"""Frozen offline checks for discovery routing and acquisition decisions."""

import unittest
from dataclasses import replace

from allocation import check_allocations, static
from amarth.discovery.constraint import Static
from observations import check_observations
from votes import check_votes, checked_designs, checked_marks


class QualificationTest(unittest.TestCase):
    def test_equal_budgets(self) -> None:
        self.assertEqual(check_allocations(), 7560)

    def test_unsafe_votes(self) -> None:
        self.assertEqual(check_votes(), 12)

    def test_incomplete_execution_never_counts_as_unanimity(self) -> None:
        fci = static(True)
        ges = fci.model_copy(update={"method": "ges"})
        pc = fci.model_copy(update={"method": "pc"})
        matrix = ((0, -1, 0), (-1, 0, 0), (0, 0, 0))
        for roster in (
            (),
            (fci, ges),
            (fci, ges, ges),
            (ges, fci, pc),
            (static(False), ges, pc),
        ):
            with self.subTest(roster=roster):
                with self.assertRaises(AssertionError):
                    checked_designs(roster, True)
                with self.assertRaises(AssertionError):
                    checked_marks(
                        tuple(Static(d, matrix, None, (), ()) for d in roster)
                    )

        complete = tuple(
            Static(d, matrix, None, (), ()) for d in (fci, ges, pc)
        )
        self.assertEqual(
            checked_marks(complete),
            dict.fromkeys(("fci", "ges", "pc"), (-1, -1)),
        )
        for broken in ((), ((0,), (0,)), ((0, 0, 0), (-1, 0, 0), (0, 0, 0))):
            with self.assertRaises(ValueError):
                checked_marks(
                    (replace(complete[0], matrix=broken), *complete[1:])
                )
        self.assertEqual(
            checked_designs((static(False),), False), (static(False),)
        )
        with self.assertRaises(AssertionError):
            checked_designs((), False)

    def test_observation_cost_and_realized_challenge(self) -> None:
        self.assertEqual(check_observations(), 120)


if __name__ == "__main__":
    unittest.main()
