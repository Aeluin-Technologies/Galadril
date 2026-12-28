"""A replacement must retract old memberships and preserve other signs."""

import unittest

from eskg.comparison.corpus import Frame
from eskg.comparison.deltas import changes


class ChangesTest(unittest.TestCase):
    def test_signed_changes_cover_empty_unchanged_and_replaced_inputs(
        self,
    ) -> None:
        before = Frame(1, 0, 0, 0, 0)
        after = Frame(2, 1, 0, 0, 0)
        self.assertEqual(list(changes(before, before)), [])
        self.assertEqual(
            list(changes(before, after)),
            [("delete", 0, 0, 0), ("insert", 0, 1, 0), ("insert", 0, 0, 1)],
        )
        self.assertEqual(
            list(changes(None, Frame(0, 0, 0, 0, 0))), [("insert", 0, 0, 2)]
        )


if __name__ == "__main__":
    unittest.main()
