"""Synthetic resource checks, without weights or retrieval inputs."""

import os
import sys
import time
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from meter import Budget, BudgetError, Report


class ReceiptTest(unittest.TestCase):
    def test_exact_limits_and_invalid_replay(self) -> None:
        cost = Report(
            1800,
            30,
            2,
            5 << 30,
            1 << 30,
            4,
            128 << 20,
            1 << 21,
            1 << 21,
            131072,
            1,
            1,
            1,
            0.02,
            True,
        )
        cost.validate()
        for malformed in (
            replace(cost, ingestion_s=1800.1),
            replace(cost, query_s=30.1),
            replace(cost, document=-1),
            replace(cost, generated=131073),
            replace(cost, auxiliary=2**21 + 1),
            replace(cost, peak_threads=5),
            replace(cost, max_gap_s=float("nan")),
            replace(cost, samples=0),
            replace(cost, peak_metal_bytes=2**30 + 1),
            replace(cost, complete=False),
        ):
            with (
                self.subTest(malformed=malformed),
                self.assertRaises(BudgetError),
            ):
                Budget(os.getpid(), Path("."), shared=malformed)


@unittest.skipUnless(sys.platform == "darwin", "Darwin accounting")
class DarwinTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_latched_failure_has_no_replay_authority(self) -> None:
        budget = Budget(os.getpid(), self.root)
        with self.assertRaisesRegex(BudgetError, "document"):
            with budget:
                budget.debit("document", 2**21)
                with self.assertRaises(BudgetError):
                    budget.debit("document", 1)
        failed = budget.failed_attempt()
        self.assertFalse(failed.complete)
        self.assertEqual(failed.document, 2**21 + 1)
        with self.assertRaises(BudgetError):
            budget.report()

    def test_timeout(self) -> None:
        with self.assertRaisesRegex(BudgetError, "timeout"):
            with Budget(os.getpid(), self.root) as budget:
                budget.query()
                with patch(
                    "meter.budget.time.monotonic",
                    return_value=budget.deadline + 1,
                ):
                    budget.check()

    def test_wait4_and_replay(self) -> None:
        with Budget(os.getpid(), self.root) as producer:
            pid = os.posix_spawn("/bin/sleep", ["sleep", "0.05"], {})
            producer.watch(pid)
            _, _, usage = os.wait4(pid, 0)
            producer.reap(pid, usage)
            producer.debit("document", 100)
            producer.query()
        cost = producer.report()
        self.assertGreater(cost.peak_rss_bytes, 0)
        self.assertGreaterEqual(cost.peak_threads, 3)
        self.assertGreater(cost.cpu_s, 0)
        with Budget(os.getpid(), self.root, shared=cost) as consumer:
            consumer.debit("document", 1)
            consumer.query()
            consumer.debit("auxiliary", 1)
        combined = consumer.report()
        self.assertEqual(combined.document, 101)
        self.assertGreaterEqual(combined.ingestion_s, cost.ingestion_s)
        self.assertGreaterEqual(combined.query_s, cost.query_s)

    def test_transient_scratch_is_latched(self) -> None:
        with self.assertRaisesRegex(BudgetError, "scratch"):
            with Budget(os.getpid(), self.root):
                path = self.root / "file"
                with path.open("wb") as stream:
                    stream.truncate(128 * 2**20 + 1)
                time.sleep(0.1)
                path.unlink()

    def test_metal_requires_signal(self) -> None:
        with self.assertRaisesRegex(BudgetError, "metal"):
            with Budget(os.getpid(), self.root, metal=True) as budget:
                budget.query()

    def test_gpu_and_rss_share_one_ceiling(self) -> None:
        with self.assertRaisesRegex(BudgetError, "memory"):
            with Budget(os.getpid(), self.root, metal=True) as budget:
                budget.metal_peak(6 * 2**30)


if __name__ == "__main__":
    unittest.main()
