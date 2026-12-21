"""Negative controls for the Bronze load report."""

import unittest
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory

from report import Point, Receipt, elapsed, read_receipts, resources


class ReportTest(unittest.TestCase):
    """Refuse to report performance unless the private receipt log is complete."""

    def test_receipt_link_is_not_evidence(self) -> None:
        """A valid marker from a different file cannot replace the log."""
        with TemporaryDirectory() as work, chdir(work):
            Path("marker").write_bytes(b"ready\n")
            Path("receipts").symlink_to("marker")
            with self.assertRaises(OSError):
                read_receipts()
            Path("receipts").unlink()
            Path("receipts").write_bytes(b"ready\n")
            self.assertEqual(read_receipts(), [])

    def test_journal(self) -> None:
        """A missing, premature or duplicate receipt invalidates the run."""
        rows: list[Receipt] = []
        for slot in range(40):
            for phase in ("read", "publish", "published"):
                rows.append(Receipt(slot=slot, phase=phase, ms=len(rows)))
        for slot in (40, 41):
            rows.append(Receipt(slot=slot, phase="denied", ms=len(rows)))
        for slot in (42, 43):
            for phase in ("read", "rejected"):
                rows.append(Receipt(slot=slot, phase=phase, ms=len(rows)))
        replay = ("failed", "denied", "read", "publish", "published", "denied")
        for phase in replay:
            slot = 45 if phase == "denied" else 44
            rows.append(Receipt(slot=slot, phase=phase, ms=len(rows)))
        before = rows[:-4]
        self.assertEqual(elapsed(rows, before), [2] * 37)
        for split in (-5, -3, -1):
            with self.assertRaises(ValueError):
                elapsed(rows, rows[:split])
        misplaced = rows.copy()
        misplaced[-5], misplaced[-4] = misplaced[-4], misplaced[-5]
        reordered = [
            row.model_copy(update={"ms": index})
            for index, row in enumerate(misplaced)
        ]
        with self.assertRaises(ValueError):
            elapsed(reordered, reordered[:-4])
        invalid = (rows[:-1], rows[1:], rows + rows[-1:], rows[2:] + rows[:2])
        for incomplete in invalid:
            with self.assertRaises(ValueError):
                elapsed(incomplete, before)

    def test_sampling(self) -> None:
        """CPU must be monotonic and bracket the measured burst."""
        start = Point(ms=10, ticks=10, hz=100, rss=1000)
        end = Point(ms=40, ticks=25, hz=100, rss=3000)
        self.assertEqual(resources([start, end], 15, 35), (0.15, 3000))
        for points in ([start], [end], [end, start]):
            with self.assertRaises(ValueError):
                resources(points, 15, 35)
        stalled = Point(ms=2040, ticks=40, hz=100, rss=2000)
        with self.assertRaises(ValueError):
            resources([start, end, stalled], 15, 2039)


if __name__ == "__main__":
    unittest.main()
