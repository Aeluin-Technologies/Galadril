"""Compare offline regime evidence with the actual Tigramite search."""

import unittest
from unittest.mock import patch

import numpy as np
from amarth.discovery.regimes import RegimeDesign, fit_regimes
from amarth.discovery.temporal import Sample
from pydantic import TypeAdapter
from tigramite.data_processing import DataFrame
from tigramite.independence_tests.parcorr import ParCorr
from tigramite.rpcmci import RPCMCI


def _design() -> RegimeDesign:
    return RegimeDesign(
        columns=("x", "y"),
        step=1,
        persistent_two_regimes=True,
        stationary_within_regime=True,
        causal_sufficiency=True,
        faithful=True,
        causal_markov=True,
        lag_one_only=True,
        linear_gaussian=True,
        selection_free=True,
        valid_serial_ci=True,
    )


def _observations(seed: int = 42, *, reverse: bool = False) -> Sample:
    values = np.random.default_rng(seed).normal(size=(448, 2))
    for t in range(1, len(values)):
        values[t, 0] += 0.6 * values[t - 1, 0]
        values[t, 1] += 0.5 * values[t - 1, 1]
        if reverse and t >= 256:
            values[t, 0] += 1.5 * values[t - 1, 1]
        else:
            values[t, 1] += (1.5 if t < 256 else -1.5) * values[t - 1, 0]
    pairs = TypeAdapter(list[tuple[float, float]]).validate_python(
        values[64:].tolist()
    )
    return tuple((i, x, y) for i, (x, y) in enumerate(pairs))


class RegimeTest(unittest.TestCase):
    def test_compare_to_official(self) -> None:
        """Retain the provider assignment even if it misses the generated switch."""
        for seed in (41, 42, 43):
            for reverse in (False, True):
                with self.subTest(seed=seed, reverse=reverse):
                    self._compare(seed, reverse)

    def _compare(self, seed: int, reverse: bool) -> None:
        rows = _observations(seed, reverse=reverse)
        data = np.asarray([(x, y) for _, x, y in rows], dtype=np.float64)
        reference = RPCMCI(
            dataframe=DataFrame(data, var_names=("X0", "X1")),
            cond_ind_test=ParCorr(significance="analytic"),
            seed=41,
            verbosity=-1,
        ).run_rpcmci(
            num_regimes=2,
            max_transitions=1,
            switch_thres=0.05,
            num_iterations=10,
            max_anneal=2,
            tau_min=1,
            tau_max=1,
            pc_alpha=0.2,
            alpha_level=0.01,
            n_jobs=1,
        )
        if reference is None:
            self.assertFalse(reverse, "No solution for the direction switch")
            with self.assertRaisesRegex(ValueError, "No successful"):
                fit_regimes(_design(), rows)
            print("regime failure", seed, reverse)
            return
        weights = reference["regimes"]
        if weights.sum(axis=1).min() < 32 or any(
            weights.item(i) not in (0.0, 1.0) for i in range(weights.size)
        ):
            self.assertFalse(reverse, "Ineligible direction-switch partition")
            print(
                "regime refusal",
                seed,
                weights.sum(axis=1),
                np.unique(weights)[:6],
            )
            with self.assertRaisesRegex(ValueError, "fractional regime"):
                fit_regimes(_design(), rows)
            return
        result = fit_regimes(_design(), rows)
        np.testing.assert_allclose(
            result.weights, reference["regimes"], atol=0, rtol=0
        )
        self.assertEqual(
            result.successful_starts, reference["error_free_annealings"]
        )
        self.assertEqual(len(result.cells), 8)
        self.assertEqual(result.last_change, 0.0)
        self.assertLessEqual(result.transitions, 1)
        self.assertEqual(len(result.weights[0]), 384)
        labels = [a > b for a, b in zip(*result.weights, strict=True)]
        mismatches = sum(label != (i < 192) for i, label in enumerate(labels))
        errors = min(mismatches, 384 - mismatches)
        first = 0 if labels[0] else 1
        expected = {(r, i, i) for r in range(2) for i in range(2)}
        expected.add((first, 0, 1))
        expected.add((1 - first, 1, 0) if reverse else (1 - first, 0, 1))
        found = set[tuple[int, int, int]]()
        for cell in result.cells:
            raw = reference["causal_results"][cell.regime]
            i, j = cell.source, cell.target
            self.assertEqual(
                cell.mark, np.asarray(raw["graph"], dtype=np.str_).item(i, j, 1)
            )
            self.assertAlmostEqual(
                cell.p_matrix,
                np.asarray(raw["p_matrix"], dtype=np.float64).item(i, j, 1),
            )
            self.assertAlmostEqual(
                cell.statistic,
                np.asarray(raw["val_matrix"], dtype=np.float64).item(i, j, 1),
            )
            if cell.mark:
                found.add((cell.regime, i, j))
        print(
            "regime diagnostic",
            seed,
            reverse,
            errors,
            result.transitions,
            result.successful_starts,
            len(found & expected),
            len(found - expected),
            len(expected - found),
        )
        if reverse:
            self.assertEqual(errors, 0)
            self.assertEqual(found, expected)

    def test_graph_must_belong_to_final_partition(self) -> None:
        """A last nonzero update leaves the fitted graphs on the prior sample."""
        first = np.repeat([1.0, 0.0], 192)
        unfinished = {
            "error_free_annealings": 2,
            "diff_g_f": ([[0.25], [0.25]], [0.25]),
            "regimes": np.stack((first, 1.0 - first)),
        }
        with (
            patch.object(RPCMCI, "run_rpcmci", return_value=unfinished),
            self.assertRaisesRegex(ValueError, "fixed point"),
        ):
            fit_regimes(_design(), _observations())

    def test_design_gate(self) -> None:
        """Refuse unsupported designs, incomplete grids and unbounded optimizer inputs."""
        rows = _observations()
        for field in (
            "persistent_two_regimes",
            "stationary_within_regime",
            "causal_sufficiency",
            "lag_one_only",
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                fit_regimes(_design().model_copy(update={field: False}), rows)
        for sample in (rows[::2], rows[:300] + rows[301:], rows * 2):
            with self.assertRaises(ValueError):
                fit_regimes(_design(), sample)


if __name__ == "__main__":
    unittest.main()
