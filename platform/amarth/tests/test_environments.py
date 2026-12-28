"""Fixed synthetic environment shifts and admission failures."""

import unittest
from random import Random
from unittest.mock import patch

import amarth.discovery.environments as environments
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
                cluster=f"subject{site}_{i}",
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
            context_origin="exogenous",
            assignment_record="synthetic_sites_v1",
        ),
        units=tuple(sample),
    )


class EnvironmentsTest(unittest.TestCase):
    def test_measurements_must_survive_binary64_conversion(self) -> None:
        """Adjacent integer measurements must not collide before commitment."""
        for field in ("parent", "target"):
            adjacent: tuple[int, int] = (2**53 + 1, -(2**53 + 1))
            for value in adjacent:
                raw: dict[str, object] = _cohort(0).units[0].model_dump()
                raw[field] = value
                with self.subTest(field=field, value=value):
                    with self.assertRaisesRegex(ValueError, "binary64"):
                        Unit.model_validate(raw)
                    with self.assertRaisesRegex(ValueError, "binary64"):
                        Unit.model_validate_json(
                            TypeAdapter(dict[str, object]).dump_json(raw)
                        )

        exact = Unit(key="unit", cluster="group", parent=2**53, target=-3)
        self.assertEqual(exact.parent, 2**53)
        self.assertEqual(exact.target, -3)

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
        self.assertEqual(result.conditional_status, "indeterminate")
        self.assertLessEqual(result.reference_in_overlap, 96)
        self.assertLessEqual(result.alternative_in_overlap, 96)

    def test_changed_slope(self) -> None:
        """Opposite slopes can preserve the marginal outcome law."""
        result = compare(_design(), _cohort(0), _cohort(1, slope=-2.0))
        self.assertTrue(result.conditional_shift.rejected)
        self.assertEqual(result.conditional_status, "challenged")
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

    def test_evidence_replay_binds_the_ordered_sampling_units(self) -> None:
        """A renamed row changes provenance even when every p-value is identical."""
        left, right = _cohort(0), _cohort(1)
        design = _design()
        result = compare(design, left, right)
        first = right.units[0].model_copy(update={"key": "other_unit"})
        renamed = right.model_copy(update={"units": (first, *right.units[1:])})
        changed = compare(design, left, renamed)
        self.assertEqual(changed.conditional_shift, result.conditional_shift)
        self.assertNotEqual(changed, result)
        self.assertEqual(result.conditional_status, "indeterminate")
        self.assertEqual(
            environments.verify(design, left, right, result.archive()), result
        )
        with self.assertRaises(ValueError):
            environments.verify(design, left, renamed, result.archive())
        with self.assertRaises(ValueError):
            environments.verify(design, left, right, result.archive() + b" ")

    def test_no_implicit_assumptions_about_clusters_or_assignment(self) -> None:
        """Previous payloads cannot silently acquire independence declarations."""
        left = _cohort(0)
        with self.assertRaises(ValueError):
            Unit.model_validate(left.units[0].model_dump(exclude={"cluster"}))
        with self.assertRaises(ValueError):
            Environment.model_validate(
                left.environment.model_dump(exclude={"context_origin"})
            )

    def test_declared_cluster_reuse_rejected_before_provider(self) -> None:
        """Distinct record names may still refer to the same effective unit."""
        left, right = _cohort(0), _cohort(1)
        with patch.object(
            environments, "CIT", side_effect=AssertionError("premature KCI")
        ) as provider:
            first = left.units[0].model_copy(update={"cluster": "shared"})
            reference = left.model_copy(
                update={"units": (first, *left.units[1:])}
            )
            for repeated in (1, 2):
                units = tuple(
                    unit.model_copy(update={"cluster": "shared"})
                    if i < repeated
                    else unit
                    for i, unit in enumerate(right.units)
                )
                alternative = right.model_copy(update={"units": units})
                with self.assertRaisesRegex(
                    ValueError, "Reused sampling cluster"
                ):
                    compare(
                        _design(),
                        reference if repeated == 1 else left,
                        alternative,
                    )
        provider.assert_not_called()

    def test_inferred_or_endogenous_regimes_cannot_define_the_test(
        self,
    ) -> None:
        """A new regime label cannot make an outcome-driven split exogenous."""
        left, right = _cohort(0), _cohort(1)
        with patch.object(
            environments, "CIT", side_effect=AssertionError("premature KCI")
        ) as provider:
            for origin in ("inferred", "endogenous", "unknown"):
                environment = left.environment.model_copy(
                    update={"regime": "next", "context_origin": origin}
                )
                with self.assertRaisesRegex(ValueError, "exogenous"):
                    compare(
                        _design(),
                        left,
                        right.model_copy(update={"environment": environment}),
                    )
        provider.assert_not_called()

    def test_range_overlap_can_hide_disjoint_support(self) -> None:
        """The central cohort lies entirely inside a gap in the outer cohort."""
        left, right = _cohort(0), _cohort(1)
        outer = tuple(
            unit.model_copy(
                update={"parent": (-1.0 if i < 48 else 1.0) * (3 + i)}
            )
            for i, unit in enumerate(left.units)
        )
        inner = tuple(
            unit.model_copy(update={"parent": i / 96.0})
            for i, unit in enumerate(right.units)
        )
        with (
            patch.object(
                environments, "CIT", side_effect=AssertionError("premature KCI")
            ) as provider,
            self.assertRaisesRegex(ValueError, "support"),
        ):
            compare(
                _design(),
                left.model_copy(update={"units": outer}),
                right.model_copy(update={"units": inner}),
            )
        provider.assert_not_called()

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
