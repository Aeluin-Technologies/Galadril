"""Synthetic resource checks, without weights or retrieval inputs."""

import os
import random
import resource
import sys
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from meter import Budget, BudgetError, Report
from meter.policy import Role


class ReceiptTest(unittest.TestCase):
    def test_exact_limits_and_invalid_replay(self) -> None:
        cost = Report(
            ingestion_s=1800,
            query_s=30,
            cpu_s=2,
            peak_rss_bytes=5 << 30,
            peak_metal_bytes=1 << 30,
            peak_threads=4,
            peak_scratch_bytes=128 << 20,
            document=1 << 21,
            auxiliary=1 << 21,
            generated=131072,
            controller_cpu_s=1,
            worker_cpu_s=1,
            samples=1,
            max_gap_s=0.02,
            complete=True,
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


class BudgetTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

        if sys.platform != "darwin":
            self.enterContext(
                patch("meter.budget.sample", return_value=(1024, 2))
            )

    def test_generated_debit_sequences(self) -> None:
        rng = random.Random(255)
        roles: tuple[Role, ...] = ("document", "auxiliary", "generated")
        expected: dict[Role, int] = {role: 0 for role in roles}
        cost: Report | None = None
        for _ in range(8):
            with Budget(os.getpid(), self.root, shared=cost) as budget:
                for _ in range(12):
                    role = rng.choice(roles)
                    delta = rng.randrange(512)
                    expected[role] += delta
                    budget.debit(role, delta)
                budget.query()
            cost = budget.report()
            self.assertEqual(expected["document"], cost.document)
            self.assertEqual(expected["auxiliary"], cost.auxiliary)
            self.assertEqual(expected["generated"], cost.generated)

    def test_uniform_controller_reservation(self) -> None:
        reserved = 512 << 20
        for high_water in (128 << 20, reserved):
            with (
                patch(
                    "meter.budget.resource.getrusage",
                    return_value=SimpleNamespace(ru_maxrss=high_water),
                ),
                Budget(
                    os.getpid(), self.root, reserve_controller=True
                ) as budget,
            ):
                budget.query()
            receipt = budget.report()
            self.assertEqual(receipt.peak_rss_bytes, reserved)
            self.assertEqual(receipt.controller_reservation_bytes, reserved)
            with self.assertRaisesRegex(BudgetError, "reservation"):
                Budget(os.getpid(), self.root, shared=receipt)
            with Budget(
                os.getpid(), self.root, reserve_controller=True, shared=receipt
            ) as consumer:
                consumer.query()
            self.assertEqual(consumer.report().peak_rss_bytes, reserved)

    def test_controller_excess_stops_admission(self) -> None:
        with (
            patch(
                "meter.budget.resource.getrusage",
                return_value=SimpleNamespace(ru_maxrss=(512 << 20) + 1),
            ),
            self.assertRaisesRegex(BudgetError, "controller_memory"),
            Budget(os.getpid(), self.root, reserve_controller=True),
        ):
            self.fail("controller breached its fixed reservation")

    def test_invalid_store_rejected(self) -> None:
        path = self.root / "file"
        path.touch()
        with self.assertRaises(BudgetError), Budget(os.getpid(), path):
            self.fail("regular files cannot serve as scratch roots")

    def test_link_rejected(self) -> None:
        (self.root / "link").symlink_to(self.root)
        with (
            self.assertRaisesRegex(BudgetError, "scratch"),
            Budget(os.getpid(), self.root),
        ):
            self.fail("linked store accepted")

    def test_failed_attempt_retains_final_child_high_water(self) -> None:
        budget = Budget(os.getpid(), self.root)
        usage = resource.getrusage(resource.RUSAGE_SELF)
        with patch("meter.budget.sample", return_value=(1024, 1)):
            with self.assertRaisesRegex(BudgetError, "document"), budget:
                budget.watch(999999)
                try:
                    budget.debit("document", 2**21 + 1)
                finally:
                    budget.reap(999999, usage)
        self.assertGreaterEqual(
            budget.failed_attempt().peak_rss_bytes, 2 * usage.ru_maxrss
        )

    def test_pending_child_rejected(self) -> None:
        with patch("meter.budget.sample", return_value=(1024, 1)):
            with (
                self.assertRaisesRegex(BudgetError, "incomplete"),
                Budget(os.getpid(), self.root) as budget,
            ):
                budget.watch(999999)
                budget.query()

    @unittest.skipUnless(sys.platform == "darwin", "Darwin accounting")
    def test_five_threads_refused(self) -> None:
        stop = threading.Event()
        threads = [threading.Thread(target=stop.wait) for _ in range(3)]
        try:
            for thread in threads:
                thread.start()
            with (
                self.assertRaisesRegex(BudgetError, "threads"),
                Budget(os.getpid(), self.root),
            ):
                self.fail("unobserved watchdog or excess threads")
        finally:
            stop.set()
            for thread in threads:
                thread.join()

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

    @unittest.skipUnless(sys.platform == "darwin", "Darwin accounting")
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
