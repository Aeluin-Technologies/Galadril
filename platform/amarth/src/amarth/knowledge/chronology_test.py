"""Exact support and order contracts for pre-alarm evidence recovery."""

import unittest
from itertools import permutations, product

from amarth.knowledge.chronology import inspect


class ChronologyTest(unittest.TestCase):
    """Preserve rival positions, strict timing and abstentions."""

    def test_strict_predecessors_with_inactive_and_tied_alarms(self) -> None:
        plan = inspect(
            ("b", "a"),
            (
                (0, "a", False),
                (1, "b", False),
                (1, "c", False),
                (2, "f", True),
                (2, "d", False),
                (4, "g", True),
                (4, "c", False),
                (4, "e", False),
                (5, "d", False),
            ),
        )
        self.assertEqual(plan.cut, 4)
        self.assertEqual(plan.tied, {"c"})
        self.assertEqual(plan.later, {"d"})
        self.assertEqual(plan.no_prior, {"e"})
        for second in permutations("abcd"):
            stable, tail = plan.complete(second)
            self.assertEqual(tuple(x for x in stable if x in "ab"), ("b", "a"))
            self.assertEqual(tail[:2], ("b", "a"))
            self.assertEqual(tail[2:], tuple(x for x in second if x in "cd"))
            for key in ("c", "d"):
                self.assertEqual(second.index(key), stable.index(key))
        for bad in (
            ("a", "b"),
            ("a", "b", "c", "d", "d"),
            ("a", "b", "d", "e"),
        ):
            with self.assertRaises(ValueError):
                plan.complete(bad)

    def test_all_short_histories_with_a_single_alarm(self) -> None:
        for keep in product((False, True), repeat=6):
            times = tuple(i for i, use in enumerate(keep) if use)
            events = sorted([(i, "x", False) for i in times] + [(3, "a", True)])
            old = ("x",) if times and all(t < 3 for t in times) else ()
            new = ("x",) if any(t < 3 for t in times) else ()
            plan = inspect(old, tuple(events))
            self.assertEqual(plan.complete(new), (new, new))
            self.assertEqual(bool(plan.masked), old != new)

    def test_fail_closed_and_unchanged_views(self) -> None:
        plan = inspect(("x",), ((1, "x", False),))
        self.assertIsNone(plan.cut)
        self.assertFalse(plan.masked)
        for events in (
            (),
            ((2, "x", False), (1, "a", True)),
            ((0, "a", True), (1, "a", False)),
            ((-1, "a", True),),
            ((0, "", True),),
            ((0, "x", False),),
        ):
            with self.assertRaises(ValueError):
                inspect((), events)
        with self.assertRaises(ValueError):
            inspect(("x", "x"), ((1, "x", False),))


if __name__ == "__main__":
    _ = unittest.main()
