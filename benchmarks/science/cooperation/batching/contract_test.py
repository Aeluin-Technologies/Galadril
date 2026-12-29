"""Keep public development panels separate even inside one LI process."""

import unittest
from dataclasses import replace
from unittest.mock import patch

from science.allocation.generator import generate
from science.cooperation.batching.peer import Arm, Panel, Study, collect
from science.cooperation.projection import Projected
from science.registers.provider import train
from science.registers.triad_reader import Batch, link, requests


class BatchTest(unittest.TestCase):
    def test_receipts_match_individual_peers_and_failures_are_atomic(
        self,
    ) -> None:
        study = Study()
        model = train()
        panels = tuple(
            Panel.admit(
                study,
                Projected.blind(
                    generate(
                        b"public development tests only!!!", "development", i
                    ).visible
                ),
            )
            for i in range(10)
        )
        with patch(
            "science.cooperation.batching.peer.link",
            side_effect=AssertionError("unexpected dispatch"),
        ):
            for bad in (
                (),
                panels + panels[:1],
                panels[:1] * 2,
                (panels[0], replace(panels[1], study=Study())),
            ):
                with (
                    self.subTest(count=len(bad)),
                    self.assertRaises(ValueError),
                ):
                    collect(study, Arm.AGEL, bad, model)

        seen = collect(study, Arm.AGEL, panels, model)
        for panel, delivery in zip(panels, seen, strict=True):
            rows = panel.prepared.rosters["AGE"]
            control = link(requests(rows, model), rows)
            self.assertEqual(delivery.source, panel.source)
            self.assertEqual(delivery.arm, Arm.AGEL)
            self.assertEqual(delivery.wire, control.wire)
            self.assertEqual(delivery.evidence, control.evidence)

        with patch(
            "science.cooperation.batching.peer.link",
            return_value=Batch(seen[-1].evidence, seen[-1].wire[:-1], 0),
        ) as broken:
            with self.assertRaises(ValueError):
                collect(study, Arm.AGEL, panels[-1:], model)
            self.assertEqual(broken.call_count, 1)
        self.assertEqual(collect(study, Arm.AGEL, panels[:1], model), seen[:1])


if __name__ == "__main__":
    unittest.main()
