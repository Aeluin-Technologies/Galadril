"""Oracle for small discordant rosters and disclosure controls for planning."""

import unittest
from itertools import combinations, product

from science.registers.checks import Panel, budget, classify, design, grade
from science.registers.cover import solve


class CheckTest(unittest.TestCase):
    def test_solver_matches_all_nonempty_families_of_three_bits(self) -> None:
        for width in range(1, 7):
            positions = range(width)
            masks = range(1, 1 << width)
            families = [
                tuple(masks),
                tuple(v for v in masks if v.bit_count() >= min(2, width)),
                tuple(v for v in masks if v.bit_count() % 2),
            ]
            if width <= 3:
                families.extend(
                    tuple(m for m, b in zip(masks, flags, strict=True) if b)
                    for flags in product((False, True), repeat=len(masks))
                )
            for family in families:
                best = min(
                    len(cols)
                    for k in range(width + 1)
                    for cols in combinations(positions, k)
                    if all(
                        any(mask & (1 << p) for p in cols) for mask in family
                    )
                )
                plan = solve(width, family)
                self.assertEqual(len(plan), best)
                self.assertTrue(
                    all(any(mask & (1 << p) for p in plan) for mask in family)
                )

    def test_two_signs_require_one_check_without_using_private_truth(
        self,
    ) -> None:
        pins = tuple(f"{i:064x}" for i in range(1, 25))
        responses = tuple(float(i) for i in range(24))
        draws = ("02" * 64,) * 12 + ("20" * 64,) * 12
        roster = Panel(pins, responses, draws)
        first = design(roster)
        self.assertEqual(len(first.selected), 1)
        self.assertEqual(budget(first), (1, 23))
        self.assertEqual(budget(None), (None, None))
        self.assertEqual(first.discordant, 4096)
        self.assertEqual(first.unresolved_fraction, 0.0)
        direct = grade(roster, first, (1,) * 12 + (0,) * 12)
        other = grade(roster, first, (0,) * 12 + (1,) * 12)
        self.assertNotEqual(direct.target, other.target)
        self.assertEqual(design(roster), first)
        with self.assertRaises(ValueError):
            design(Panel((pins[0],) * 24, responses, draws))
        with self.assertRaises(ValueError):
            design(Panel(pins, responses, draws[:-1]))
        with self.assertRaises(ValueError):
            grade(Panel(pins[::-1], responses, draws), first, (1,) * 24)

    def test_empty_cover_can_hide_an_opposite_label(self) -> None:
        pins = tuple(f"{i:064x}" for i in range(1, 25))
        responses = tuple(float(i) for i in range(24))
        panel = Panel(pins, responses, ("0" * 128,) * 12 + ("2" * 128,) * 12)
        plan = design(panel)
        self.assertEqual(plan.selected, ())
        self.assertEqual(budget(plan), (0, 24))
        report = grade(panel, plan, (0,) * 12 + (1,) * 12)
        self.assertFalse(report.represented)
        self.assertEqual(report.projected, "negative")
        self.assertEqual(report.target, "positive")
        self.assertEqual(classify(None), "unavailable")
        self.assertEqual(classify(0.0), "zero")
        self.assertEqual(classify(-1e-14), "negative")


if __name__ == "__main__":
    unittest.main()
