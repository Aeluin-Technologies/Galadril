"""Non-disclosure requires independent evidence from both tenants."""

import unittest
from uuid import uuid4

from scientific.scope import reviewed_prototype, verify_view


class ScopeTest(unittest.TestCase):
    def test_disposable_identity_state(self) -> None:
        revision = uuid4()
        row = (True, True, revision)
        self.assertIsNone(reviewed_prototype([]))
        self.assertEqual(reviewed_prototype([row]), revision)
        for rows in (
            [row, row],
            [(False, True, revision)],
            [(True, False, revision)],
            [(True, True, None)],
        ):
            with self.assertRaises(AssertionError):
                reviewed_prototype(rows)

    def test_colliding_keys(self) -> None:
        row = ("local", 3, "ready", True, True, 1, 1)
        verify_view("local", 3, [row])
        for rows in (
            [],
            [row, row],
            [("peer", *row[1:])],
            [("local", 2, *row[2:])],
            [("local", 3, "checking", True, True, 1, 1)],
            [("local", 3, "ready", False, True, 1, 1)],
            [("local", 3, "ready", True, False, 1, 1)],
            [("local", 3, "ready", True, True, 2, 1)],
            [("local", 3, "ready", True, True, 1, 0)],
        ):
            with self.assertRaises(AssertionError):
                verify_view("local", 3, rows)


if __name__ == "__main__":
    unittest.main()
