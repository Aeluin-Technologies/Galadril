"""Contract checks against a known temporal mechanism and fixed holdouts."""

import unittest
from dataclasses import replace
from random import Random

from science.contracts import Edge, Observation
from science.engine import discover, forecast, rank_causes


def _window(seed: int, n: int, shift: float = 0.0) -> list[Observation]:
    rng = Random(seed)
    values = [rng.gauss(0, 1) + shift for _ in range(n + 2)]
    return [
        Observation(
            index=i,
            timestamp=str(i * 0.25),
            values=(
                ("x1", str(values[i + 2])),
                ("x2", str(3 * values[i] + rng.gauss(0, 0.2))),
            ),
        )
        for i in range(n)
    ]


LINK = Edge(source="x1", target="x2", lag=2)


class EngineTest(unittest.TestCase):
    def test_alignment_requires_shared_cadence(self) -> None:
        normal, incident = _window(46, 64), _window(47, 32)
        slower = [
            replace(row, timestamp=str(i)) for i, row in enumerate(incident)
        ]
        with self.assertRaises(ValueError):
            rank_causes(normal, slower, (LINK,))

    def test_scale_invariance_under_consistent_unit_changes(self) -> None:
        for seed in range(10):
            training, incident = (
                _window(seed + 100, 64),
                _window(seed + 200, 30, 2),
            )
            transformed = [
                replace(
                    row,
                    values=tuple(
                        (name, str(float(value) * 3 + 5))
                        for name, value in row.values
                    ),
                )
                for row in training + incident
            ]
            self.assertEqual(
                rank_causes(training, incident, (LINK,)),
                rank_causes(transformed[:64], transformed[64:], (LINK,)),
            )

    def test_calendar_cadence(self) -> None:
        rows = [
            replace(row, timestamp=f"2020-01-01 01:00:00.{index:06d}")
            for index, row in enumerate(_window(0, 40))
        ]
        self.assertEqual(
            forecast(rows, "x1", 1), (float(rows[-1].values[0][1]),)
        )

    def test_amarth_recovers_lag_in_samples(self) -> None:
        """Exercise actual Amarth on continuous nonperiodic input."""
        self.assertIn(LINK, discover(_window(42, 256), 3))

    def test_index_and_cadence_must_agree(self) -> None:
        history = _window(43, 64)
        for i in (0, 2, 11, 42):
            for bad in (
                replace(history[i], index=i + 1),
                replace(history[i], timestamp=str(i + 100)),
                replace(history[i], values=history[i].values[::-1]),
                replace(history[i], values=(("x1", ""), ("x2", "1"))),
            ):
                rows = history.copy()
                rows[i] = bad
                with self.assertRaises(ValueError):
                    discover(rows, 1)

    def test_no_empty_discovery_on_unusable_evidence(self) -> None:
        for n, lag in ((0, 1), (12, 1), (32, 0), (64, 32)):
            with self.assertRaises(ValueError):
                discover(_window(4, n), lag)

    def test_persistence_and_recursive_prediction(self) -> None:
        history = [
            Observation(index=i, timestamp=str(i), values=(("x1", str(i)),))
            for i in range(64)
        ]
        self.assertEqual(forecast(history, "x1", 2), (63, 63))
        for index, value in enumerate(forecast(history, "x1", 4, order=1)):
            self.assertAlmostEqual(value, 64 + index)
        with self.assertRaises(ValueError):
            forecast(history, "x1", 3, order=2)

    def test_diagnose_source_given_an_expert_or_a_fitted_graph(self) -> None:
        healthy = _window(44, 256)
        incident = _window(45, 50, 8)
        for edges in ((LINK,), discover(healthy, 3)):
            self.assertEqual(rank_causes(healthy, incident, edges)[0], "x1")
        with self.assertRaises(ValueError):
            rank_causes(healthy, incident[:2], (LINK,))
        with self.assertRaises(ValueError):
            rank_causes(healthy, incident, (LINK, LINK))


if __name__ == "__main__":
    unittest.main()
