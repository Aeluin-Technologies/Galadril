"""A separate synthetic revision overlay must preserve real ordinals."""

import unittest
from dataclasses import replace

from eskg.tgb.revisions import Stamp, control, select


class RevisionsTest(unittest.TestCase):
    def test_delete_reinsert_and_late_correction(self) -> None:
        original, deleted, reinstated, corrected = control(42, 100)
        history = (original, deleted, reinstated, corrected)
        self.assertEqual(select(history, 100, 8), original)
        self.assertIsNone(select(history, 100, 9))
        self.assertEqual(select(history, 100, 12), reinstated)
        self.assertIsNone(select(history, 100, 15))
        self.assertEqual(select(history, 99, 15), corrected)
        self.assertIsNone(select(history, 99, 14))
        self.assertEqual(select(history, 100, 5), original)

    def test_mixed_ordinals_gaps_and_invalid_clocks_fail(self) -> None:
        original, deleted, reinstated, _ = control(42, 100)
        for history in (
            (original, replace(deleted, ordinal=41)),
            (original, reinstated),
            (original, replace(deleted, stamp=Stamp(7, 9, 8))),
            (original, replace(deleted, stamp=original.stamp)),
        ):
            with self.assertRaises(ValueError):
                select(history, 100, 100)


if __name__ == "__main__":
    unittest.main()
