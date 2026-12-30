"""Contract checks with fabricated registers and no generated cohort."""

import unittest
from dataclasses import replace
from hashlib import sha256
from unittest.mock import patch

from pydantic import TypeAdapter
from science.allocation.generator import Pair, Panel, Row
from science.cooperation.projection import Projected
from science.cooperation.review_cohort import coordinates, fit_panel, main
from science.cooperation.seal import NAMES, Block


def _roster(start: int) -> tuple[Row, ...]:
    def pair(i: int) -> Pair:
        return Pair(f"{i:064x}", (0, 0, 0), (0, 0, 0, 0))

    return tuple(
        (pair(i), pair(i + 1), pair(i + 2))
        for i in range(start, start + 72, 3)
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


if __name__ == "__main__":
    unittest.main()
