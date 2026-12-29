"""Development controls for blinded split-register trials."""

import unittest
from dataclasses import fields, replace
from math import inf, nan
from statistics import mean

from science.allocation.generator import (
    Panel,
    development_intake,
    fingerprint,
    generate,
    grade,
    oracle_contrast,
)

_KEY = b"public development tests only!!!"


class GeneratorTest(unittest.TestCase):
    def test_supplement_preserves_intact_trial_without_duplication(
        self,
    ) -> None:
        for index in range(4):
            trial = generate(_KEY, "development", index)
            baseline = development_intake(_KEY, index)
            self.assertEqual(len(baseline), 256)
            self.assertEqual(len(set(baseline)), 256)
            self.assertEqual(baseline[:24], trial.visible.baselines)
            self.assertEqual(development_intake(_KEY, index), baseline)

    def test_no_overlap_is_retained_and_inconsistent_allocation_fails(
        self,
    ) -> None:
        trial = generate(_KEY, "development", 7)
        factual = tuple(a for a, _ in trial.truth.potential)
        controls = replace(trial.visible, responses=factual)
        truth = replace(
            trial.truth,
            recipients=(1,) * 24,
            assignments=(0,) * 24,
            panel_digest=fingerprint(controls),
        )
        self.assertIsNone(
            oracle_contrast(replace(trial, visible=controls, truth=truth))
        )
        with self.assertRaises(ValueError):
            grade(replace(truth, assignments=(1,) * 24), 0.0)

    def test_blind_roster_and_consistent_counterfactuals(self) -> None:
        self.assertEqual(
            {field.name for field in fields(Panel)},
            {"layout", "sources", "responses", "audits", "baselines"},
        )
        seen: set[str] = set()
        effects: set[float] = set()
        layouts: set[int] = set()
        for index in range(32):
            trial = generate(_KEY, "development", index)
            panel, truth = trial.visible, trial.truth
            effects.add(truth.effect)
            layouts.add(panel.layout)
            self.assertEqual(len(panel.responses), 24)
            self.assertEqual(len(panel.baselines), 24)
            self.assertEqual(len(panel.audits), 2)
            self.assertTrue(all(0 <= count <= 32 for count in panel.audits))
            self.assertEqual(len(panel.sources), 2)
            left, right = panel.sources
            for source in panel.sources:
                self.assertEqual(len(source), 24)
                for row in source:
                    self.assertEqual(len(row), 3)
                    for pair in row:
                        self.assertRegex(pair.alias, r"^[0-9a-f]{64}$")
                        self.assertNotIn(pair.alias, seen)
                        seen.add(pair.alias)
                        for codes, sizes in (
                            (pair.intake, (8, 16, 32)),
                            (pair.receipt, (8, 16, 32, 32)),
                        ):
                            for code, size in zip(codes, sizes, strict=True):
                                self.assertIn(code, range(size))
            for a, b in zip(left, right, strict=True):
                for pair, other in zip(a, b, strict=True):
                    self.assertEqual(pair.intake, other.intake)
            for y, z, (control, treated) in zip(
                panel.responses, truth.assignments, truth.potential, strict=True
            ):
                self.assertIn(z, (0, 1))
                self.assertAlmostEqual(treated - control, truth.effect)
                self.assertEqual(y, treated if z else control)
            expected = mean(
                y
                for y, z in zip(panel.responses, truth.assignments, strict=True)
                if z
            ) - mean(
                y
                for y, z in zip(panel.responses, truth.assignments, strict=True)
                if not z
            )
            oracle = oracle_contrast(trial)
            if oracle is None:
                self.fail("Development fixture lost overlap")
            self.assertAlmostEqual(oracle, expected)
        self.assertEqual(layouts, {0, 1})
        self.assertTrue(min(effects) < 0 < max(effects))
        self.assertIn(0.0, effects)

    def test_commitments_bind_distinct_scopes(self) -> None:
        first = generate(_KEY, "development", 12)
        second = generate(_KEY, "development", 12)
        self.assertEqual(first, second)
        self.assertEqual(fingerprint(first), fingerprint(second))
        panel = first.visible
        self.assertNotEqual(fingerprint(panel), fingerprint(first.truth))
        self.assertNotEqual(fingerprint(panel), fingerprint(first))
        changed = replace(
            panel, responses=tuple(y + 1 for y in panel.responses)
        )
        self.assertNotEqual(fingerprint(changed), fingerprint(panel))
        with self.assertRaises(ValueError):
            oracle_contrast(replace(first, visible=changed))
        with self.assertRaises(ValueError):
            grade(replace(first.truth, effect=first.truth.effect + 1), 0.0)
        self.assertNotEqual(
            fingerprint(first),
            fingerprint(generate(_KEY[::-1], "development", 12)),
        )

    def test_loss_uses_structural_effect_and_includes_refusals(self) -> None:
        for index in range(8):
            truth = generate(_KEY, "development", index).truth
            self.assertEqual(grade(truth, truth.effect), 0.0)
            self.assertAlmostEqual(grade(truth, truth.effect + 0.5), 0.25)
            for estimate in (None, 1e300, -1e300, inf, nan):
                self.assertEqual(grade(truth, estimate), 1.0)

    def test_invalid_coordinates_are_rejected(self) -> None:
        for key, split, index in (
            (b"", "development", 1),
            (_KEY, "development", -1),
            (_KEY, "development", True),
            (_KEY, "dev", 0),
        ):
            with self.assertRaises(ValueError):
                generate(key, split, index)


if __name__ == "__main__":
    unittest.main()
