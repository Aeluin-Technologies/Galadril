"""Small independent oracles for the private diagnostic scorer."""

import unittest
from itertools import combinations, product
from math import inf, nan, sqrt

from science.contracts import Edge
from science.metrics import forecast, graph, identity, paired, pinball, ranking


def link(a: str, b: str, lag: int = 1) -> Edge:
    return Edge(
        source=f"x{'abc'.index(a)}", target=f"x{'abc'.index(b)}", lag=lag
    )


class RelationTests(unittest.TestCase):
    def test_graph_edits(self) -> None:
        ab, ba = link("a", "b"), link("b", "a")
        predicted = [ba, link("b", "c", 2)]
        result = graph([ab, link("b", "c", 5)], predicted)
        self.assertEqual(result.shd, 1)
        self.assertEqual(result.topology.f1, 0.5)
        self.assertEqual(result.temporal.f1, 0)
        self.assertEqual(result.matched_delays, 1)
        self.assertEqual(result.delay_mae, 3)
        self.assertEqual(graph([ab, ba], [ba]).shd, 1)
        self.assertEqual(graph([ab, ba], []).shd, 2)
        self.assertIsNone(graph([], []).topology.f1)
        self.assertIsNone(graph([ab], []).topology.precision)
        self.assertIsNone(graph([ab], [ab, link("a", "b", 2)]).delay_mae)
        with self.assertRaises(ValueError):
            graph([], [ba, ba])

    def test_all_two_node_graphs(self) -> None:
        links = [link(a, b) for a, b in product("ab", repeat=2)]
        graphs = [g for count in range(5) for g in combinations(links, count)]
        for actual, predicted in product(graphs, repeat=2):
            forward = graph(actual, predicted)
            backward = graph(predicted, actual)
            self.assertEqual(forward.shd, backward.shd)
            self.assertEqual(forward.shd == 0, actual == predicted)
            self.assertEqual(forward.topology.fp, backward.topology.fn)

    def test_partitions_against_explicit_pair_oracle(self) -> None:
        populations = [
            dict(zip("abcd", values, strict=True))
            for values in product("xy", repeat=4)
        ]

        def links(groups: dict[str, str]) -> set[tuple[str, str]]:
            return {
                (a, b)
                for a, b in combinations(groups, 2)
                if groups[a] == groups[b]
            }

        for actual, predicted in product(populations, repeat=2):
            observed = identity(actual, predicted)
            truth, trial = links(actual), links(predicted)
            self.assertEqual(observed.tp, len(truth & trial))
            self.assertEqual(observed.fp, len(trial - truth))
            self.assertEqual(observed.fn, len(truth - trial))
        with self.assertRaises(ValueError):
            identity({"a": "x", "b": "x"}, {"a": "y"})

    def test_rank_counts_omitted_causes(self) -> None:
        result = ranking(["a", "b"], ["c", "b", "a"], 2)
        self.assertEqual(
            (result.hit, result.recall, result.reciprocal_rank),
            (True, 0.5, 0.5),
        )
        self.assertEqual(ranking(["a"], [], 1).reciprocal_rank, 0)
        with self.assertRaises(ValueError):
            ranking(["a"], ["a", "a"], 1)
        with self.assertRaises(ValueError):
            ranking([], ["a"], 1)
        with self.assertRaises(ValueError):
            identity({"x": "a"}, {"x": ""})


class PredictiveTests(unittest.TestCase):
    def test_interpolation_stays_finite(self) -> None:
        trial = {"a": 1e307, "b": 1e307}
        score = paired(dict.fromkeys(trial, 0.0), trial, seed=1)
        self.assertEqual((score.lower, score.upper), (1e307, 1e307))

    def test_forecast(self) -> None:
        score = forecast(
            [1, 4], [1, 2], lower=[1, 1], upper=[2, 3], coverage=0.8
        )
        self.assertEqual(score.mae, 1)
        self.assertAlmostEqual(score.rmse, sqrt(2))
        if score.interval is None:
            self.fail("Missing calibration")
        self.assertEqual(score.interval.empirical, 0.5)
        self.assertAlmostEqual(score.interval.gap, -0.3)
        self.assertEqual(score.interval.width, 1.5)
        self.assertIsNone(forecast([1], [1]).interval)
        self.assertAlmostEqual(pinball([1, 4], [2, 2], 0.9), 0.95)

    def test_refuse_incomplete_or_nonfinite(self) -> None:
        with self.assertRaises(ValueError):
            pinball([1.0], [1.0], nan)
        for bad in ([inf], [nan], [], [1.0, 2.0]):
            with self.assertRaises(ValueError):
                forecast([1.0], bad)
            with self.assertRaises(ValueError):
                pinball([1.0], bad, 0.5)
        with self.assertRaises(ValueError):
            forecast([1], [2], coverage=0.8)
        with self.assertRaises(ValueError):
            forecast([1], [2], lower=[2], upper=[1], coverage=0.8)
        with self.assertRaises(ValueError):
            forecast([1], [2], lower=[1], upper=[2], coverage=1.0)

    def test_pairs_by_key(self) -> None:
        actual = {"a": 1.0, "b": 100.0, "c": 15.0}
        trial = {"b": 103.0, "a": 4.0, "c": 18.0}
        score = paired(actual, trial, seed=12)
        self.assertEqual((score.mean, score.lower, score.upper), (3, 3, 3))
        trial["a"] -= 9
        self.assertEqual(
            paired(actual, trial, seed=7),
            paired(actual, dict(reversed(trial.items())), seed=7),
        )
        del trial["a"]
        with self.assertRaises(ValueError):
            paired(actual, trial, seed=1)
        with self.assertRaises(ValueError):
            paired(trial, trial, seed=1, draws=0)
        with self.assertRaises(ValueError):
            paired(trial, dict.fromkeys(trial, nan), seed=1)


if __name__ == "__main__":
    unittest.main()
