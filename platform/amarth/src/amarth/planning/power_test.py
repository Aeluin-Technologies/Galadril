"""Sufficient power requires a valid provider and a certified integer boundary."""

import unittest
from unittest.mock import patch

from amarth.planning.power import independent_groups

_PROVIDER = "statsmodels.stats.power.TTestIndPower"


class IndependentGroupsTest(unittest.TestCase):
    def test_change_of_units_keeps_the_same_real_power_boundary(self) -> None:
        """Rescaling both arms preserves the standardized mean difference."""
        original = independent_groups(1.0, 2.0)
        self.assertEqual(original.per_arm, 33)
        self.assertLess(original.previous_power, 0.8)
        self.assertGreaterEqual(original.power, 0.8)
        for exponent in (-200, -8, 8, 200):
            scale = 2.0**exponent
            with self.subTest(exponent=exponent):
                self.assertEqual(
                    independent_groups(scale, 2.0 * scale * scale), original
                )

    def test_refuse_nonphysical_and_unrepresentable_designs(self) -> None:
        for bad in (0.0, -1.0, float("nan"), float("inf")):
            for delta, variance in ((bad, 1.0), (1.0, bad)):
                with self.subTest(delta=delta, variance=variance):
                    with self.assertRaisesRegex(ValueError, "power design"):
                        independent_groups(delta, variance)
        for delta, variance in ((1e308, 5e-324), (5e-324, 1e308)):
            with self.assertRaisesRegex(ValueError, "standardized effect"):
                independent_groups(delta, variance)

    def test_refuse_incompatible_power_provider(self) -> None:
        with patch("amarth.planning.power.version", return_value="0.14.0"):
            with self.assertRaisesRegex(ValueError, "power provider"):
                independent_groups(1.0, 2.0)
        with patch(
            "amarth.planning.power.import_module", return_value=object()
        ):
            with self.assertRaisesRegex(TypeError, "statsmodels power"):
                independent_groups(1.0, 2.0)
        with patch(_PROVIDER, return_value=object()):
            with self.assertRaisesRegex(TypeError, "independent groups"):
                independent_groups(1.0, 2.0)

    def test_refuse_invalid_probabilities_at_each_integer(self) -> None:
        for bad in (None, True, float("nan"), float("inf"), -0.01, 1.01):
            for index in range(3):
                answers: list[object] = [0.1, 0.79, 0.81]
                answers[index] = bad
                with (
                    self.subTest(index=index, bad=bad),
                    patch(f"{_PROVIDER}.solve_power", return_value=32.4),
                    patch(f"{_PROVIDER}.power", side_effect=answers),
                    self.assertRaisesRegex(ValueError, "numerical power"),
                ):
                    independent_groups(1.0, 2.0)

    def test_refuse_unusable_group_sizes(self) -> None:
        for root in (None, 33, float("nan"), float("inf"), 2.0, float(1 << 53)):
            with (
                self.subTest(root=root),
                patch(f"{_PROVIDER}.solve_power", return_value=root),
                self.assertRaisesRegex(ValueError, "group size"),
            ):
                independent_groups(1.0, 2.0)
        with (
            patch(f"{_PROVIDER}.power", return_value=0.8),
            self.assertRaisesRegex(ValueError, "minimum sample size"),
        ):
            independent_groups(1.0, 2.0)

    def test_refuse_both_sides_of_an_incorrect_root(self) -> None:
        """A fabricated root cannot overrule the provider's actual power."""
        for root in (31.7, 33.2):
            with (
                self.subTest(root=root),
                patch(f"{_PROVIDER}.solve_power", return_value=root),
                self.assertRaisesRegex(ValueError, "integer power boundary"),
            ):
                independent_groups(1.0, 2.0)


if __name__ == "__main__":
    unittest.main()
