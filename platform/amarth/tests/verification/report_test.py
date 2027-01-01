"""Verify report custody, accounting and provider failures without a study."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import patch

import numpy as np
from amarth.reassessment.authority import Evidence, Scope
from amarth.trials.plots import Pair
from verification import accounting, randomization, verification_report
from verification.accounting import Study, audit
from verification.decision import Orientation, Review, Verdict

_SCOPE = Scope("private", "control", "decision", 1, "b" * 64)


def _plot(value: float) -> Pair:
    """Supply a parsed control value without reading historical observations."""
    return Pair(
        label="control",
        positions=((1, 1), (1, 2), (2, 1), (2, 2)),
        treated=value,
        control=1.0,
    )


class CustodyTest(TestCase):
    """The report must reject a changed source before computing or exporting."""

    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.enterContext(
            patch.object(
                verification_report, "__file__", str(self.root / "entry.py")
            )
        )
        self.exports: list[tuple[str, bytes]] = []
        self.enterContext(
            patch.object(verification_report, "publish", new=self.collect)
        )
        grain = b"control"
        (self.root / "oats.input").write_bytes(grain)
        self.enterContext(
            patch.object(
                verification_report, "_OATS", sha256(grain).hexdigest()
            )
        )
        self.write_values(b"[1,-1,2,-2,3,-3,4,-4,5,-5]")

    def collect(self, name: str, data: bytes) -> None:
        """Observe attempted publications, including on an exception path."""
        self.exports.append((name, data))

    def write_values(self, data: bytes) -> None:
        """Pin the exact control octets in a separate commitment."""
        (self.root / "wear.input").write_bytes(data)
        (self.root / "wear.digest").write_text(
            sha256(data).hexdigest() + "\n", encoding="ascii"
        )

    def test_change(self) -> None:
        """Replacing the bytes without changing the registered hash aborts."""
        (self.root / "wear.input").write_bytes(b"[]")
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            verification_report.main()
        self.assertEqual(self.exports, [])

    def test_roster(self) -> None:
        """A consistent digest cannot make a short roster admissible."""
        self.write_values(b"[1,2]")
        with self.assertRaisesRegex(ValueError, "Incomplete paired wear"):
            verification_report.main()
        self.assertEqual(self.exports, [])

    def test_units(self) -> None:
        """Reject a reading that cannot be represented in the fixed unit."""
        with (
            patch.object(
                verification_report, "pairs", return_value=(_plot(1.125),) * 18
            ),
            self.assertRaisesRegex(ValueError, "Unrepresentable"),
        ):
            verification_report.main()
        self.assertEqual(self.exports, [])

    def test_release(self) -> None:
        """Check both signed orientations, integer conversion and single release."""
        studies: list[Study] = []

        def record(study: Study) -> dict[str, object]:
            studies.append(study)
            return {"source": study.scope.snapshot}

        with (
            patch.object(
                verification_report, "pairs", return_value=(_plot(1.25),) * 18
            ),
            patch.object(verification_report, "audit", new=record),
        ):
            verification_report.main()
        first, second = studies
        self.assertEqual(first.values, (1, -1, 2, -2, 3, -3, 4, -4, 5, -5))
        self.assertEqual(second.values, (1,) * 18)
        (receipt,) = self.exports
        self.assertEqual(receipt[0], "verification.json")
        self.assertTrue(receipt[1].endswith(b"\n"))
        self.assertEqual(
            first.scope.snapshot,
            sha256(b'["wear",[1,1,2,2,3,3,4,4,5,5]]').hexdigest(),
        )
        self.assertEqual(
            second.scope.snapshot,
            sha256(b'["oats",[' + b"1," * 17 + b"1]]").hexdigest(),
        )
        for study, data in (
            (first, b"[1,-1,2,-2,3,-3,4,-4,5,-5]"),
            (second, b"control"),
        ):
            digest = sha256(data).hexdigest()
            expected = f'"{study.scope.investigation}": {{"custody": "{digest}", "source": "{study.scope.snapshot}"}}'
            self.assertIn(expected.encode(), receipt[1])


class ConsistencyTest(TestCase):
    """Malformed inputs cannot produce favorable early stopping costs."""

    def test_provider(self) -> None:
        """Detect provider drift and incomplete or invalid null distributions."""
        with (
            patch.object(randomization, "version", return_value="other"),
            self.assertRaisesRegex(ValueError, "Unreviewed"),
        ):
            randomization.critical((1, 1))
        for values in ((1.0,), (0.0, 0.0, 0.0, float("nan")), (0.0,) * 4):
            reply = SimpleNamespace(
                null_distribution=np.asarray(values, dtype=np.float64)
            )
            with (
                patch.object(
                    randomization, "permutation_test", return_value=reply
                ),
                self.assertRaises(ValueError),
            ):
                randomization.critical((1, 1))

    def test_illegal_stops(self) -> None:
        """Wrong decisions, missing full decisions and unlogged reads must fail."""
        study = Study(_SCOPE, (1, 1))
        a = Verdict.ABSTAIN
        bad = Review(_SCOPE, a, (), Verdict.REFUTED)
        missing = Review(_SCOPE, a, (), a)
        proof = Evidence(
            _SCOPE,
            "pair/0",
            "c" * 64,
            frozenset({_SCOPE.snapshot}),
            frozenset(),
        )
        unlogged = Review(
            _SCOPE, a, (Orientation(0, 1, proof),), Verdict.NOT_REFUTED
        )
        for replies, failure in (
            ((bad,), "Incorrect early"),
            ((missing,) * 6, "Missing complete"),
            ((missing, missing, unlogged), "Incorrect disclosure"),
        ):
            with (
                patch.object(accounting, "review", side_effect=replies),
                self.assertRaisesRegex(ValueError, failure),
            ):
                audit(study)


if __name__ == "__main__":
    main()
