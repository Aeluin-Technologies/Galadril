"""A change in the inspection law must never change a frozen forecast."""

import unittest
from fractions import Fraction as F

from science.causrca_eval.active import plan
from science.causrca_eval.sensitivity import audit, inspect_plan


class SensitivityTest(unittest.TestCase):
    def test_outside_can_mimic_a_named_rival(self) -> None:
        table = plan((("a",),), "a")
        result = inspect_plan(table)
        if result is None:
            self.fail("Expected a purchased reading")
        self.assertEqual(result.brier_net.nominal, table.expected_net)
        self.assertLess(result.brier_net.minimum, 0)
        self.assertEqual(result.decision.minimum, 0)
        self.assertEqual(result.decision.maximum, F(3, 20))
        self.assertEqual(table.active, "a")

    def test_refuse_new_input_and_modified_branches(self) -> None:
        with self.assertRaises(ValueError):
            audit(b"{}\n" * 14)
        self.assertIsNone(inspect_plan(plan((), None)))
        table = plan((("a",), ("b",)), "a")
        table.branches["a"] = (table.prior, table.prior)
        with self.assertRaises(ValueError):
            inspect_plan(table)


if __name__ == "__main__":
    unittest.main()
