"""Finite, exact checks on evidence, refusal, and adaptive spending."""

import unittest
from fractions import Fraction
from itertools import product
from math import log

from amarth.knowledge.sequential import Monitor, Policy, Step, allocate


class EvidenceTest(unittest.TestCase):
    """No replication of a label and no peeking at future rows."""

    def test_conditional_mean_at_every_binary_prefix(self) -> None:
        for prefix in product((0, 1), repeat=5):
            children: list[Fraction] = []
            for label in (0, 1):
                monitor = Monitor(2, (0,))
                for t, old in enumerate(prefix):
                    monitor.update(old, (float(t), 1.0))
                parent = monitor.wealth
                monitor.update(label, (1.0, 1.0))
                children.append(monitor.wealth / parent)
            self.assertEqual(sum(children), 2)

    def test_same_assignment_mixed_once_and_forecast_uses_joint_bins(
        self,
    ) -> None:
        monitor = Monitor(2, (1,))
        monitor.update(1, (0.0, 0.0))
        monitor.update(1, (1.0, 0.0))
        self.assertEqual(monitor.wealth, Fraction(11, 8))
        # First sensor entered new bin. The constant sensor stayed in bin 2.
        q = (2 * 0.75 + 9 * (5 / 6)) / 11
        self.assertAlmostEqual(
            monitor.priority(10),
            (q * log(2 * q) + (1 - q) * log(2 * (1 - q))) / log(80 / 11),
        )
        self.assertAlmostEqual(
            monitor.priority(2),
            (q * log(2 * q) + (1 - q) * log(2 * (1 - q))) / log(16 / 11),
        )
        with self.assertRaises(ValueError):
            monitor.priority(1)

    def test_half_wealth_protection_even_for_wrong_advice(self) -> None:
        neutral, bad = Monitor(2, ()), Monitor(2, (0,))
        for t in range(90):
            for monitor in (neutral, bad):
                monitor.update(t % 2, (0.0, float(t % 2)))
            self.assertGreaterEqual(2 * bad.wealth, neutral.wealth)
        self.assertGreater(neutral.wealth, bad.wealth)

    def test_invalid_rows_are_atomic(self) -> None:
        for width in (0, 65):
            with self.assertRaises(ValueError):
                Monitor(width, ())
        monitor = Monitor(1, ())
        for label, row in ((2, (1.0,)), (1, ()), (0, (float("nan"),))):
            with self.assertRaises(ValueError):
                monitor.update(label, row)
        monitor.update(0, (1.0,))
        self.assertEqual(monitor.wealth, 1)
        for advice in ((0, 0), (-1,), (1,)):
            with self.assertRaises(ValueError):
                Monitor(1, advice)


class AllocationTest(unittest.TestCase):
    """Protect baseline first passages and price only actual reads."""

    def test_late_crossing_is_not_visible_to_planner(self) -> None:
        wait = Step(False, 0.0)
        hot = Step(False, 1.0)
        hit = Step(True, 0.0)
        streams = ((hit, wait), (wait, wait, wait), (wait, hot, hit))
        for policy, use, decisions in (
            (Policy.FIXED, (2, 2, 2), (True, False, False)),
            (Policy.BALANCED, (1, 3, 2), (True, False, False)),
            (Policy.FORECAST, (1, 2, 3), (True, False, True)),
        ):
            result = allocate(tuple(iter(s) for s in streams), 2, policy)
            self.assertEqual(tuple(item.cost for item in result), use)
            self.assertEqual(tuple(item.rejected for item in result), decisions)

    def test_exhaustion_and_refusals(self) -> None:
        wait = Step(False, 0.0)
        hit = Step(True, 0.0)
        result = allocate(
            (iter((hit,)), iter((wait, wait))), 2, Policy.BALANCED
        )
        self.assertEqual(sum(s.cost for s in result), 3)
        with self.assertRaises(ValueError):
            allocate((iter((wait,)),), 2, Policy.FIXED)
        with self.assertRaises(ValueError):
            allocate((iter((wait,)),), 0, Policy.FORECAST)
        with self.assertRaises(ValueError):
            Step(False, float("nan"))


if __name__ == "__main__":
    unittest.main()
