"""Deterministic checks on cost, lag indexing and the protected ceiling."""

import unittest
from unittest.mock import patch

from amarth.knowledge.sequential import Monitor, Policy, allocate
from science.causal_memory.wind_input import Experiment
from science.causal_memory.wind_replay import Plan, ceiling, reveal, study


class ReplayTest(unittest.TestCase):
    """Check row charging independently of the device archive."""

    def test_prefixes_and_placebo(self) -> None:
        rows = ((0, (0.0,) * 11),) * 50
        for lag in (False, True):
            for policy in Policy:
                stream = reveal(rows, (), lag, policy)
                (item,) = allocate((stream,), 50, policy)
                self.assertTrue(item.rejected)
                self.assertEqual(
                    item.cost, 50 if policy == Policy.FIXED else 15 + int(lag)
                )

    def test_lagged_prediction_uses_current_label_only(self) -> None:
        rows = ((0, (1.0,) * 11), (1, (2.0,) * 11), (0, (3.0,) * 11))
        observations: list[tuple[int, tuple[float, ...]]] = []
        original = Monitor.update

        def record(
            monitor: Monitor, label: int, values: tuple[float, ...]
        ) -> None:
            observations.append((label, values))
            original(monitor, label, values)

        with patch.object(Monitor, "update", record):
            self.assertEqual(
                len(tuple(reveal(rows, (), True, Policy.FIXED))), 3
            )
            self.assertEqual(
                observations,
                [(1, rows[0][1]), (0, rows[1][1])],
            )

    def test_cost_audit_and_absorption(self) -> None:
        fixture = Experiment("hatch", ((0, (1.0,) * 11),) * 50)
        result = study((fixture,) * 28, ((4, 5, 6, 7),) * 28, False)
        self.assertEqual(len(result.lanes), 9)
        self.assertEqual(set(result.ceilings.values()), {(28, 28)})
        for lane in result.lanes:
            self.assertTrue(all(item.rejected for item in lane.spend))
            self.assertEqual(
                sum(item.cost for item in lane.spend),
                1400 if lane.policy == Policy.FIXED else 420,
            )

    def test_pending_forecast_never_changes_a_decision(self) -> None:
        rows = tuple((i % 2, (1.0,) * 11) for i in range(51))
        offers = tuple(reveal(rows, (), False, Policy.FORECAST))
        self.assertFalse(any(step.rejected for step in offers))
        self.assertEqual([step.priority for step in offers[:50]], [0.0] * 50)
        self.assertGreater(offers[-1].priority, 0.0)

    def test_separate_descriptive_budget(self) -> None:
        rows = tuple((i % 2, (1.0,) * 11) for i in range(49))
        subject = Experiment("load_out", rows)
        result = study((subject,) * 28, ((1, 3),) * 28, True, Plan.DESCRIPTIVE)
        self.assertEqual(len(result.lanes), 9)
        for lane in result.lanes:
            self.assertFalse(any(entry.rejected for entry in lane.spend))
            self.assertEqual(sum(entry.cost for entry in lane.spend), 1372)
        self.assertEqual(ceiling((10, 89), Plan.DESCRIPTIVE), (1, 1))
        self.assertEqual(ceiling((10, 89)), (2, 2))
        with self.assertRaises(ValueError):
            study((subject,) * 28, ((1, 3),) * 28, True)

    def test_upper_bounds(self) -> None:
        self.assertEqual(ceiling((None, 90, 10)), (2, 2))
        self.assertEqual(ceiling((None, 90, 11)), (2, 1))
        self.assertEqual(ceiling((60, 60, None)), (2, 0))
        self.assertEqual(ceiling((1, None, None)), (1, 1))


if __name__ == "__main__":
    unittest.main()
