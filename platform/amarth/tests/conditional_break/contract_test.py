"""Finite conditional checks without opening the study tapes."""

import unittest

import numpy as np
from amarth.discovery.breaks import BreakDesign
from amarth.discovery.conditional import conditional_break, rank_probability


class ConditionalTest(unittest.TestCase):
    def test_ties(self) -> None:
        """All ties are counted against rejection, including at the boundary."""
        self.assertEqual(rank_probability(0.5, (0.5,) * 399), 1.0)
        self.assertEqual(rank_probability(0.5, (0.1,) * 399), 1 / 400)
        for larger in range(400):
            draws = (0.5,) * larger + (0.1,) * (399 - larger)
            self.assertEqual(rank_probability(0.5, draws) <= 0.05, larger < 20)
        for invalid in ((0.1,) * 398, (float("nan"),) * 399):
            with self.assertRaises(ValueError):
                rank_probability(0.5, invalid)

    def test_explicit_residuals(self) -> None:
        """Use direct least-squares projections at every possible date."""
        data = np.random.default_rng(8143).normal(size=(257, 2))
        sample = tuple(
            (i * 3 + 9, data.item(i, 0), data.item(i, 1))
            for i in range(len(data))
        )
        design = BreakDesign(
            columns=("x", "y"),
            step=3,
            gaussian_var_one=True,
            exogenous_timing=True,
            fixed_horizon=True,
        )
        result = conditional_break(design, sample, seed=53)
        odd = range(1, 256, 2)
        d = np.column_stack(
            (
                np.ones(len(odd)),
                data[:-2:2, 0],
                data[1:-1:2, 0],
                data[2::2, 0],
                data[:-2:2, 1],
                data[2::2, 1],
            )
        )
        y = data[1:-1:2, 1]
        z = y - d @ np.linalg.lstsq(d, y, rcond=None)[0]
        scores: list[float] = []
        # Compare the entire rank to independent least-squares projections.
        draws = np.random.default_rng(53).standard_normal((399, len(odd)))
        projected = draws.T - d @ np.linalg.lstsq(d, draws.T, rcond=None)[0]
        extrema = np.zeros(399, dtype=np.float64)
        for k in range(16, len(odd) - 15):
            w = np.zeros(len(odd))
            w[:k] = data[: 2 * k : 2, 0] - data[1 : 2 * k : 2, 0]
            a = w - d @ np.linalg.lstsq(d, w, rcond=None)[0]
            scores.append(
                abs(float(a @ z))
                / (float(np.linalg.norm(a)) * float(np.linalg.norm(z)))
            )
            maxima = np.abs(a @ projected) / (
                float(np.linalg.norm(a)) * np.linalg.norm(projected, axis=0)
            )
            extrema = np.maximum(extrema, maxima)
        self.assertAlmostEqual(result.statistic, max(scores), places=11)
        self.assertEqual(
            result.probability,
            (1 + np.count_nonzero(extrema >= max(scores))) / 400,
        )
        self.assertEqual(
            result.peak_time,
            sample[2 * (16 + scores.index(max(scores))) + 1][0],
        )
        self.assertEqual(result, conditional_break(design, sample, seed=53))
        reduced = sample[:-1]
        shifted = reduced[:-1] + ((reduced[-1][0], 0.0, 12.0),)
        self.assertEqual(
            conditional_break(design, reduced, seed=53),
            conditional_break(design, shifted, seed=53),
        )
        for bad in (sample[:101] + sample[102:], sample * 2):
            with self.assertRaises(ValueError):
                conditional_break(design, bad, seed=53)
        for seed in (-1, 2**63, True):
            with self.assertRaises(ValueError):
                conditional_break(design, sample, seed=seed)
        with self.assertRaises(ValueError):
            conditional_break(
                design.model_copy(update={"fixed_horizon": False}),
                sample,
                seed=53,
            )


if __name__ == "__main__":
    unittest.main()
