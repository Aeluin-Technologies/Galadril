"""Contract checks with fabricated registers and no generated cohort."""

import unittest
from collections.abc import Callable
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from pydantic import TypeAdapter
from science.allocation.generator import Pair, Panel, Row
from science.allocation.grading import Trial, Truth, fingerprint
from science.cooperation.isolation import Batch, Result
from science.cooperation.isolation import Panel as SealedPanel
from science.cooperation.projection import Projected
from science.cooperation.review_cohort import coordinates, fit_panel, main
from science.cooperation.seal import NAMES, Block


def _roster(start: int) -> tuple[Row, ...]:
    def pair(i: int) -> Pair:
        return Pair(f"{i:064x}", (0, 0, 0), (0, 0, 0, 0))

    return tuple(
        (pair(i), pair(i + 1), pair(i + 2)) for i in range(start, start + 72, 3)
    )


class CohortTest(unittest.TestCase):
    """Ensure phase separation and transport of exactly the frozen arms."""

    def test_domain_and_contiguous_ranges(self) -> None:
        for phase in ("calibration", "evaluation"):
            key = sha256(
                b"amarth/reassessment/v1/" + phase.encode("ascii")
            ).digest()
            for i in range(8):
                self.assertEqual(
                    coordinates(phase, i),
                    (key, range(200 * i, 200 * i + 200)),
                )

    def test_reject_out_of_scope_before_generation(self) -> None:
        with patch("science.cooperation.review_cohort.generate") as generate:
            for phase, shard in (
                ("development", 0),
                ("test", 0),
                ("evaluation", -1),
                ("calibration", 8),
                ("calibration", True),
            ):
                with self.assertRaises(ValueError):
                    main(phase, shard)
            generate.assert_not_called()

    def setUp(self) -> None:
        self.visible = Panel(
            0, (_roster(0), _roster(72)), (1.0,) * 24, (5, 6), ()
        )
        self.raw = TypeAdapter(Projected).dump_json(
            Projected.blind(self.visible)
        )
        self.scores = {name: (0.25,) * 24 for name in NAMES}
        self.block = Block(
            sha256(self.raw).hexdigest(),
            "a" * 64,
            "b" * 64,
            False,
            self.scores,
            {},
            {},
        )

    def test_preserve_twelve_arms_and_refusal(self) -> None:
        views = {**self.scores, "same_A": (0.75,) * 24}
        panel = fit_panel(self.visible, self.block, views)
        self.assertEqual(panel.projection, self.raw)
        self.assertEqual(panel.scores, self.scores)
        self.assertEqual(len(panel.scores), 12)
        self.assertEqual(panel.responses, self.visible.responses)

        scores = self.scores.copy()
        del scores["A"]
        failed = replace(
            self.block, scores=scores, refusals={"A": "provider_error"}
        )
        panel = fit_panel(self.visible, failed, scores)
        self.assertNotIn("A", panel.scores)
        with self.assertRaises(ValueError):
            fit_panel(self.visible, failed, views)

    def test_reject_replacement_and_changed_history(self) -> None:
        with self.assertRaises(ValueError):
            fit_panel(
                self.visible, self.block, {**self.scores, "A": (0.5,) * 24}
            )
        with self.assertRaises(ValueError):
            fit_panel(
                replace(self.visible, audits=(6, 5)), self.block, self.scores
            )

    def test_acquisition_retains_only_checked_pairs(self) -> None:
        """Exercise actual artifact writes without creating a study subject."""
        truth = Truth(
            (0, 1) * 12,
            0.0,
            "stable",
            (1, 0) * 12,
            ((1.0, 1.0),) * 24,
            "R",
            fingerprint(self.visible),
        )
        case = Trial(self.visible, truth)
        prefix = "science.cooperation.review_cohort."

        def rotate(
            panels: tuple[SealedPanel, ...],
            names: tuple[str, ...],
            *,
            record: Callable[[int, str], None],
        ) -> dict[str, Batch]:
            for name in names:
                record(0, name)
            digest = sha256(panels[0].wire + b"\n").hexdigest()
            result = Result(panels[0].source, "no_overlap", None, None, 0, 0)
            return {k: Batch((result,), digest, 5, 7, 9) for k in names}

        with TemporaryDirectory() as scratch:
            home = Path(scratch).resolve()
            for name in (
                "projected.jsonl",
                "decisions.jsonl",
                "model.json",
                "flat.json",
                "linking.json",
                "wires.bin",
                "receipts.jsonl",
            ):
                (home / name).write_bytes(b"fixture")
            with (
                patch(
                    prefix + "coordinates", return_value=(b"fixture", range(1))
                ),
                patch(prefix + "generate", return_value=case),
                patch(
                    prefix + "freeze",
                    return_value=((self.block,), (self.scores,)),
                ),
                patch(prefix + "rotating", side_effect=rotate),
                patch(prefix + "sample", return_value={}),
                patch(prefix + "output_directory", return_value=home),
                patch("science.evidence.output_directory", return_value=home),
            ):
                main("calibration", 0)
            manifest = (home / "manifest.json").read_bytes()
            self.assertIn(b'"valid":true', manifest)
            review = (home / "review.jsonl").read_bytes()
            self.assertEqual(review.count(b'"direct":null'), len(NAMES))
            self.assertNotIn(b'"assignments"', review)
            self.assertIn(
                b'"assignments"', (home / "grades.jsonl").read_bytes()
            )
            self.assertIn(sha256(review).hexdigest().encode(), manifest)

    def test_refusal_retains_failed_manifest_and_both_outputs(self) -> None:
        """A missing provider score must invalidate even a complete trace."""
        scores = self.scores.copy()
        del scores["AL"]
        block = replace(
            self.block, scores=scores, refusals={"AL": "provider_error"}
        )
        truth = Truth(
            (0, 1) * 12,
            0.0,
            "stable",
            (1, 0) * 12,
            ((1.0, 1.0),) * 24,
            "R",
            fingerprint(self.visible),
        )
        case = Trial(self.visible, truth)
        prefix = "science.cooperation.review_cohort."

        def rotate(
            panels: tuple[SealedPanel, ...],
            names: tuple[str, ...],
            *,
            record: Callable[[int, str], None],
        ) -> dict[str, Batch]:
            (panel,) = panels
            digest = sha256(panel.wire + b"\n").hexdigest()
            batches: dict[str, Batch] = {}
            for name in names:
                record(0, name)
                status = "provider_error" if name == "AL" else "no_overlap"
                result = Result(panel.source, status, None, None, 0, 0)
                batches[name] = Batch((result,), digest, 5, 7, 9)
            return batches

        with TemporaryDirectory() as scratch:
            home = Path(scratch).resolve()
            for name in (
                "projected.jsonl",
                "decisions.jsonl",
                "model.json",
                "flat.json",
                "linking.json",
                "wires.bin",
                "receipts.jsonl",
            ):
                (home / name).write_bytes(b"fixture")
            with (
                patch(
                    prefix + "coordinates", return_value=(b"fixture", range(1))
                ),
                patch(prefix + "generate", return_value=case),
                patch(prefix + "freeze", return_value=((block,), (scores,))),
                patch(prefix + "rotating", side_effect=rotate),
                patch(prefix + "sample", return_value={}),
                patch(prefix + "output_directory", return_value=home),
                patch("science.evidence.output_directory", return_value=home),
                self.assertRaisesRegex(RuntimeError, "Retained incomplete"),
            ):
                main("evaluation", 0)
            manifest = (home / "manifest.json").read_bytes()
            self.assertIn(b'"valid":false', manifest)
            self.assertIn(b'"failure":"RuntimeError"', manifest)
            self.assertIn(b'"completed":[[0,"A"],[0,"AG"]', manifest)
            review = (home / "review.jsonl").read_bytes()
            grades = (home / "grades.jsonl").read_bytes()
            self.assertIn(b'"AL":{"status":"provider_error"', review)
            for payload in (review, grades):
                self.assertIn(sha256(payload).hexdigest().encode(), manifest)

    def test_incomplete_wave_invalidates_before_release(self) -> None:
        """A missing selector cannot yield a grade or a successful manifest."""
        prefix = "science.cooperation.review_cohort."

        def partial(
            panels: tuple[SealedPanel, ...],
            names: tuple[str, ...],
            *,
            record: Callable[[int, str], None],
        ) -> dict[str, Batch]:
            self.assertEqual(len(panels), 1)
            for name in names:
                record(0, name)
            return {}

        with TemporaryDirectory() as scratch:
            home = Path(scratch).resolve()
            with (
                patch(
                    prefix + "coordinates", return_value=(b"fixture", range(1))
                ),
                patch(
                    prefix + "generate",
                    return_value=SimpleNamespace(visible=self.visible),
                ),
                patch(
                    prefix + "freeze",
                    return_value=((self.block,), (self.scores,)),
                ),
                patch(prefix + "rotating", side_effect=partial),
                patch(prefix + "sample", return_value={}),
                patch("science.evidence.output_directory", return_value=home),
                self.assertRaisesRegex(
                    ValueError, "Invalid reassessment roster"
                ),
            ):
                main("evaluation", 0)
            manifest = (home / "manifest.json").read_bytes()
            self.assertIn(b'"valid":false', manifest)
            self.assertIn(b'"failure":"ValueError"', manifest)
            self.assertNotIn(b'"digests"', manifest)
            self.assertFalse((home / "review.jsonl").exists())
            self.assertFalse((home / "grades.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
