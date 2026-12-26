"""Fixed synthetic environment shifts and admission failures."""

import unittest
from random import Random

import numpy as np
from amarth.discovery.environments import (
    Binding,
    Cohort,
    Comparison,
    Environment,
    Unit,
    compare,
)
from causallearn.utils.cit import CIT
from pydantic import TypeAdapter


def _design() -> Comparison:
    return Comparison(
        parent="x",
        target="y",
        independent_units=True,
        comparable_measurement=True,
        common_support=True,
        no_outcome_selection=True,
        target_not_intervened=True,
    )


def _cohort(site: int, *, slope: float = 2.0, shift: float = 0.0) -> Cohort:
    rng = Random(42 + site)
    sample: list[Unit] = []
    for i in range(96):
        x = rng.gauss(shift, 1)
        sample.append(
            Unit(
                key=f"site{site}_{i}",
                parent=x,
                target=slope * x + rng.gauss(0, 0.4),
            )
        )
    return Cohort(
        binding=Binding(tenant="alpha", projection="a" * 64),
        environment=Environment(
            source=f"source_{site}",
            region=f"region_{site}",
            start=1000,
            end=2000,
            policy="policy_a",
            regime="baseline",
            protocol="independent_sites",
        ),
        units=tuple(sample),
    )


class EnvironmentsTest(unittest.TestCase):
    def test_direct_kci(self) -> None:
        """Check each unrounded probability against a separately built input."""
        for right in (
            _cohort(1),
            _cohort(1, shift=0.9),
            _cohort(1, slope=-2.0),
        ):
            left = _cohort(0)
            rows = left.units + right.units
            matrix = np.column_stack(
                (
                    [unit.target for unit in rows],
                    np.repeat([0.0, 1.0], 96),
                    [unit.parent for unit in rows],
                )
            )
            direct = CIT(
                matrix,
                method="kci",
                approx=True,
                est_width="empirical",
                use_gp=False,
            )
            result = compare(_design(), left, right)
            for field, raw in (
                (result.parent_shift, direct(2, 1, ())),
                (result.target_shift, direct(0, 1, ())),
                (result.conditional_shift, direct(0, 1, (2,))),
            ):
                p = TypeAdapter(float).validate_python(raw, strict=True)
                self.assertAlmostEqual(field.raw_p, p, places=12)
                self.assertEqual(field.rejected, p <= 0.05 / 3)
            print(
                "KCI raw",
                result.parent_shift.raw_p,
                result.target_shift.raw_p,
                result.conditional_shift.raw_p,
            )

    def test_upstream_shift(self) -> None:
        """A shifted parent changes the marginal outcome even with an unchanged slope."""
        result = compare(_design(), _cohort(0), _cohort(1, shift=0.9))
        self.assertTrue(result.parent_shift.rejected)
        self.assertTrue(result.target_shift.rejected)
        self.assertFalse(result.conditional_shift.rejected)
        self.assertEqual(result.reference.region, "region_0")
        self.assertEqual(result.alternative.region, "region_1")
        self.assertEqual(result.per_environment, 96)

    def test_changed_slope(self) -> None:
        """Opposite slopes can preserve the marginal outcome law."""
        result = compare(_design(), _cohort(0), _cohort(1, slope=-2.0))
        self.assertTrue(result.conditional_shift.rejected)
        self.assertLessEqual(result.conditional_shift.raw_p, 0.05 / 3)
        self.assertEqual(result.binding, _cohort(0).binding)

    def test_scope_and_units(self) -> None:
        """Environment metadata must never authorize cross-scope comparisons."""
        left, right = _cohort(0), _cohort(1)
        for field, value in (("tenant", "beta"), ("projection", "b" * 64)):
            binding = right.binding.model_copy(update={field: value})
            with self.subTest(field=field), self.assertRaises(ValueError):
                compare(
                    _design(),
                    left,
                    right.model_copy(update={"binding": binding}),
                )
        for units in (
            left.units,
            right.units[:-1],
            (right.units[0],) * 96,
            tuple(u.model_copy(update={"parent": 1.0}) for u in right.units),
            _cohort(1, shift=20).units,
        ):
            with self.assertRaises(ValueError):
                compare(
                    _design(), left, right.model_copy(update={"units": units})
                )

    def test_time_is_insufficient(self) -> None:
        """Adjacent windows alone never become two scientific environments."""
        left, right = _cohort(0), _cohort(1)
        later = left.environment.model_copy(update={"start": 2000, "end": 3000})
        with self.assertRaises(ValueError):
            compare(
                _design(), left, right.model_copy(update={"environment": later})
            )
        for field in (
            "independent_units",
            "common_support",
            "no_outcome_selection",
            "comparable_measurement",
            "target_not_intervened",
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                compare(
                    _design().model_copy(update={field: False}), left, right
                )


if __name__ == "__main__":
    unittest.main()
