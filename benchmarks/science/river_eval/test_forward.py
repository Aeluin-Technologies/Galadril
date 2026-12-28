"""Regression tests for the matched raw forecast protocol."""

import unittest
from datetime import datetime, timedelta
from random import Random

from science.river_eval import Series
from science.river_eval.forward import histories, predict, revision, verified


def _series(year: int = 2023) -> Series:
    rng = Random(59)
    start = datetime(year, 9, 9)
    return Series(
        timestamps=tuple(
            (start + timedelta(minutes=15 * i)).isoformat() for i in range(138)
        ),
        values=tuple(tuple(rng.random() for _ in range(3)) for _ in range(138)),
    )


class ForwardTest(unittest.TestCase):
    def test_tail_cannot_change_forecast(self) -> None:
        """Mutation of any held-out cell must leave its own fit unchanged."""
        source = _series()
        changed = Series(
            timestamps=source.timestamps,
            values=source.values[:128] + ((None, 999.0, 999.0),) * 10,
        )
        before = list(histories(source))
        after = list(histories(changed))
        self.assertEqual(len(before), 2)
        self.assertEqual(before[0], after[0])
        self.assertNotEqual(before[1], after[1])
        result = predict(before[0])
        self.assertEqual(result, predict(after[0]))
        self.assertEqual(result.persistence[0], (source.values[127][0],) * 4)
        self.assertEqual(len(result.coefs or ()), 3)
        self.assertIsNone(predict(after[1]).coefs)

    def test_grid(self) -> None:
        """Reject a dropped timestamp even if all other samples are regular."""
        source = _series()
        with self.assertRaises(ValueError):
            tuple(
                histories(
                    Series(
                        timestamps=source.timestamps[:65]
                        + source.timestamps[66:],
                        values=source.values[:-1],
                    )
                )
            )

    def test_ledger(self) -> None:
        """Reject a missing, duplicated, reordered or extra prediction."""
        requests = tuple(histories(_series()))
        replies = tuple(map(predict, requests))
        self.assertEqual(verified(requests, replies), replies)
        for bad in (replies[:1], replies[::-1], replies * 2, (replies[0],) * 2):
            with self.assertRaises(ValueError):
                verified(requests, bad)

    def test_revision(self) -> None:
        """A later level shift cannot be backdated into the first review."""
        old = _series()
        current = _series(2024)
        future = Series(
            timestamps=current.timestamps,
            values=current.values[:128] + ((100.0, 100.0, 100.0),) * 10,
        )
        self.assertEqual(revision(old, current), revision(old, future))
        high = Series(
            timestamps=current.timestamps, values=((100.0, None, 0.5),) * 138
        )
        change = revision(old, high)
        self.assertEqual(change.flags, (True, None, False))
        self.assertEqual(change.status, "review_transfer")
        with self.assertRaises(ValueError):
            revision(current, old)


if __name__ == "__main__":
    unittest.main()
