"""Only an exact, independently granted LI cut can enter the study."""

import subprocess
import unittest
from pathlib import Path

from amarth.trials.identity import World, contrast, validate


def source(cut: int) -> bytes:
    """Load an untouched export of the synthetic LI journal."""
    return (
        Path(__file__).with_name("fixtures") / f"anchor-{cut}.json"
    ).read_bytes()


def approved(cut: int, raw: bytes) -> bool:
    """Exercise the offline GOL host at a revision chosen outside the offer."""
    process = subprocess.run(
        [Path(__file__).with_name("review_oats"), f"anchor-{cut}"],
        input=raw,
        capture_output=True,
        check=False,
        timeout=15,
    )
    if process.returncode == 1 and not process.stdout and not process.stderr:
        return False
    if process.returncode or process.stdout != b"IdentityHypothesis\n":
        raise RuntimeError("Unexpected verifier failure")
    return True


class IdentityTransferTest(unittest.TestCase):
    def test_scoped_journal_cuts(self) -> None:
        """The caller cannot roll back, substitute a model or promote a decision."""
        for cut in (1, 2):
            raw = source(cut)
            self.assertTrue(approved(cut, raw))
            for invalid in (
                source(3 - cut),
                raw + b" ",
                raw.replace(b"tenantA", b"tenantB"),
                raw.replace(b"Hypothesis", b"Accept"),
                raw.replace(b'"selectors":[11]', b'"selectors":[]'),
                raw.replace(b'"model_version":12', b'"model_version":13'),
                raw.replace(b'"valid_until":70', b'"valid_until":71'),
                raw.replace(b'"probability":0.83', b'"probability":0.73'),
                raw.replace(b'"profile":', b'"profile":null,"profile":', 1),
                b"",
                raw * 10,
            ):
                self.assertNotEqual(invalid, raw)
                self.assertFalse(approved(cut, invalid))
        self.assertFalse(approved(3, source(2)))

    def test_outcome_blind_weighted_contrast(self) -> None:
        """Only full conditional laws are propagated under the common estimand."""
        expected = (0.8308697086756139 - 0.09485855434540742) / 9
        for revision, target in ((1, expected), (2, -expected)):
            raw = source(revision)
            study = contrast(raw, revision, approved)
            control = contrast(raw, revision, approved, complement=True)
            self.assertEqual(study.archive, raw)
            self.assertEqual(study.revision, revision)
            self.assertEqual(study.graph.status, "assumed")
            self.assertEqual(study.method.name, "amarth.identity_sensitivity")
            self.assertAlmostEqual(study.mean, target, places=10)
            self.assertAlmostEqual(study.mean, -control.mean, places=10)
            self.assertGreater(study.between_variance, 0)
            self.assertAlmostEqual(
                study.between_variance, control.between_variance
            )
            self.assertNotEqual(study.outcomes, control.outcomes)
            for i, (branch, alternate) in enumerate(
                zip(study.branches, control.branches, strict=True)
            ):
                self.assertEqual(branch.world.labels, (0, 1, i))
                self.assertEqual(branch.world, alternate.world)
                self.assertEqual(branch.effect.adjustment, ())
                self.assertAlmostEqual(branch.effect.ate, (1 / 9, -1 / 9, 0)[i])
            self.assertEqual(len(study.branches), 3)
            self.assertAlmostEqual(
                sum(b.world.probability for b in study.branches), 1
            )
            self.assertFalse(study.independent_linkage_evidence)

    def test_no_release_after_revocation_or_correction(self) -> None:
        """Any missing branch or stale grant invalidates the combined result."""
        raw = source(1)
        calls: list[int] = []

        def revoke(cut: int, data: bytes) -> bool:
            calls.append(cut)
            return len(calls) == 1 and approved(cut, data)

        with self.assertRaises(PermissionError):
            contrast(raw, 1, revoke)
        self.assertEqual(calls, [1, 1])
        with self.assertRaises(PermissionError):
            contrast(raw, 2, approved)
        with self.assertRaises(PermissionError):
            contrast(raw.replace(b"Exact", b"Abstained"), 1, approved)

    def test_historical_and_current_grants_are_distinct(self) -> None:
        """A corrected current cut cannot authorize a valid historical archive."""

        def current(cut: int, data: bytes) -> bool:
            return cut == 2 and approved(cut, data)

        with self.assertRaises(PermissionError):
            contrast(source(1), 1, current)
        history = contrast(source(1), 1, approved)
        corrected = contrast(source(2), 2, current)
        self.assertAlmostEqual(history.mean, -corrected.mean)

    def test_exhaustive_support_or_refusal(self) -> None:
        """A missing or repeated assignment cannot be renormalized away."""
        a = World(labels=(0, 1, 0), probability=0.6)
        b = World(labels=(0, 1, 1), probability=0.2)
        c = World(labels=(0, 1, 2), probability=0.2)
        self.assertEqual(validate((c, b, a)), (a, b, c))
        for worlds in ((a, b), (a, b, b), (a, a, c), (a, b, c, c)):
            with self.assertRaises(ValueError):
                validate(worlds)
        for mass in (0.0, -0.5, 1.01, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                World(labels=(0, 1, 1), probability=mass)


if __name__ == "__main__":
    unittest.main()
