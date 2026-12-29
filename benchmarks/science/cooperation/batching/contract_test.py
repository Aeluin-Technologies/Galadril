"""Keep public development panels separate even inside one LI process."""

import signal
import subprocess
import unittest
from contextlib import nullcontext
from dataclasses import replace
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

from science.allocation.generator import generate
from science.cooperation.batching.peer import Arm, Panel, Study, collect
from science.cooperation.batching.watch import Journal, supervise
from science.cooperation.projection import Projected
from science.registers.provider import train
from science.registers.triad_reader import Batch, link, requests


class BatchTest(unittest.TestCase):
    def test_receipts_match_individual_peers_and_failures_are_atomic(
        self,
    ) -> None:
        study = Study()
        model = train()
        all_panels = tuple(
            Panel.admit(
                study,
                Projected.blind(
                    generate(
                        b"public development tests only!!!", "development", i
                    ).visible
                ),
            )
            for i in range(11)
        )
        self.assertEqual(len({p.source for p in all_panels}), 11)
        panels = all_panels[:10]
        with patch(
            "science.cooperation.batching.peer.link",
            side_effect=AssertionError("unexpected dispatch"),
        ):
            for bad in (
                (),
                all_panels,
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
            return_value=Batch(
                tuple(e for d in seen for e in d.evidence),
                b"".join(d.wire for d in seen)[:-1],
                0,
            ),
        ) as broken:
            with self.assertRaises(ValueError):
                collect(study, Arm.AGEL, panels, model)
            self.assertEqual(broken.call_count, 1)
        self.assertEqual(collect(study, Arm.AGEL, panels[:1], model), seen[:1])

    def test_partial_run_keeps_completed_cost_and_sanitized_failure(
        self,
    ) -> None:
        stream = BytesIO()
        journal = Journal(stream)
        with journal.group(0), journal.attempt("AL"):
            pass
        with (
            self.assertRaises(ValueError),
            journal.group(1),
            journal.attempt("AGEL"),
        ):
            raise ValueError("private fixture")
        lines = stream.getvalue().splitlines()
        self.assertIn(b'"elapsed_ns"', lines[0])
        self.assertIn(b'"completed"', lines[0])
        self.assertIn(b'"group": 1', lines[-1])
        self.assertIn(b'"AGEL": "ValueError"', lines[-1])
        self.assertNotIn(b"private fixture", stream.getvalue())
        self.assertNotIn(b'"completed"', lines[-1])

    def test_worker_deadline_kills_only_its_session_and_waits(self) -> None:
        wait = Mock()
        worker = SimpleNamespace(
            pid=456,
            wait=wait,
            communicate=Mock(
                side_effect=subprocess.TimeoutExpired("worker", 900)
            ),
        )
        with (
            patch(
                "subprocess.Popen", return_value=nullcontext(worker)
            ) as launch,
            patch("os.killpg") as terminate,
        ):
            with self.assertRaises(subprocess.TimeoutExpired):
                supervise(["worker"], b"payload", {})
            self.assertTrue(launch.call_args.kwargs["start_new_session"])
            terminate.assert_called_once_with(456, signal.SIGKILL)
            wait.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
