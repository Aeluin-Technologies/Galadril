"""Negative controls for the Bronze load report."""

import unittest

from report import Point, Receipt, elapsed, resources


class ReportTest(unittest.TestCase):
    """Refuse to report performance unless the private receipt log is complete."""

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
        self.assertEqual(elapsed(rows), [2] * 37)
        invalid = (rows[:-1], rows[1:], rows + rows[-1:], rows[2:] + rows[:2])
        for incomplete in invalid:
            with self.assertRaises(ValueError):
                elapsed(incomplete)

    def test_sampling(self) -> None:
        """CPU must be monotonic and bracket the measured burst."""
        start = Point(ms=10, ticks=10, hz=100, rss=1000)
        end = Point(ms=40, ticks=25, hz=100, rss=3000)
        self.assertEqual(resources([start, end], 15, 35), (0.15, 3000))
        for points in ([start], [end], [end, start]):
            with self.assertRaises(ValueError):
                resources(points, 15, 35)


if __name__ == "__main__":
    unittest.main()
