"""Compare offline regime evidence with the actual Tigramite search."""

import os
import unittest
from itertools import pairwise
from math import exp, fsum, log, log1p, pi
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from amarth.discovery.regimes import (
    BreakDesign,
    RegimeDesign,
    fit_regimes,
    screen_break,
)
from amarth.discovery.temporal import Sample
from numpy.typing import NDArray
from pydantic import TypeAdapter
from science.evidence import publish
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


def _break_design() -> BreakDesign:
    return BreakDesign(
        columns=("x", "y"),
        step=1,
        gaussian_var_one=True,
        exogenous_timing=True,
        fixed_horizon=True,
    )


def _series(seed: int, slope: float) -> tuple[Sample, int]:
    """Pair designs on the same Gaussian tape with a concealed random date."""
    rng = np.random.default_rng(np.random.SeedSequence((20261228, 73, seed)))
    switch = int(rng.integers(64, 321))
    noise = rng.normal(size=(448, 2))
    sample: list[tuple[int, float, float]] = []
    x, y = 0.0, 0.0
    for i in range(-64, 384):
        beta = slope if i < switch else -slope
        u = float(noise.item(i + 64, 0))
        v = float(noise.item(i + 64, 1))
        x, y = 0.6 * x + u, 0.5 * y + beta * x + 0.4 * u + v
        if i >= 0:
            sample.append((i, x, y))
    return tuple(sample), switch


def _predictive(rows: Sample) -> float:
    """Reference score from sequential bivariate Student predictions."""
    covariance = np.eye(3)
    mean = np.zeros((3, 2), dtype=np.float64)
    scale = np.eye(2)
    total = 0.0
    for j, ((_, x, y), (_, u, v)) in enumerate(pairwise(rows)):
        inputs = np.array([1.0, x, y])
        weighted = covariance @ inputs
        inflation = 1.0 + float(inputs @ weighted)
        delta = np.array([u, v]) - inputs @ mean
        distance = float(delta @ np.linalg.solve(scale, delta))
        total += log((j + 2) / (2 * pi * inflation)) - 0.5 * log(
            float(np.linalg.det(scale))
        )
        total -= (j + 4) * 0.5 * log1p(distance / inflation)
        scale += np.outer(delta, delta) / inflation
        mean += np.outer(weighted, delta) / inflation
        covariance -= np.outer(weighted, weighted) / inflation
    return total


def _fitted(rows: Sample) -> float:
    """Direct least squares with a full residual covariance matrix."""
    n = len(rows) - 1
    values = np.asarray([(x, y) for _, x, y in rows], dtype=np.float64)
    features = np.column_stack((np.ones(n), values[:-1]))
    coefficients = np.linalg.lstsq(features, values[1:], rcond=None)[0]
    residual: NDArray[np.float64] = values[1:] - features @ coefficients
    scatter = np.asarray(residual.T @ residual, dtype=np.float64)
    determinant = (
        scatter.item(0, 0) * scatter.item(1, 1) - scatter.item(0, 1) ** 2
    ) / n**2
    return -n * (1 + log(2 * pi) + 0.5 * log(determinant))


def _publish_breaks(archive: list[str]) -> None:
    if os.environ.get("TEST_UNDECLARED_OUTPUTS_DIR"):
        publish("breaks.csv", ("\n".join(archive) + "\n").encode("ascii"))


class BreakArchiveTest(unittest.TestCase):
    def test_reject_foreign_directory(self) -> None:
        """A writable directory cannot replace this target's evidence tree."""
        with TemporaryDirectory() as work:
            with patch.dict(os.environ, {"TEST_UNDECLARED_OUTPUTS_DIR": work}):
                with self.assertRaises(ValueError):
                    _publish_breaks(["rejected"])
            self.assertEqual(list(Path(work).iterdir()), [])

    def test_preserve_first_archive(self) -> None:
        """Use an isolated runfiles layout so the real scan owns its output."""
        with TemporaryDirectory() as work:
            config = Path(work).resolve() / "bazel-out" / "config"
            workspace = config / "bin" / "scan.runfiles" / "_main"
            target = config / "testlogs" / "scan" / "test.outputs"
            target.mkdir(parents=True)
            with (
                patch.object(Path, "cwd", return_value=workspace),
                patch.dict(
                    os.environ, {"TEST_UNDECLARED_OUTPUTS_DIR": str(target)}
                ),
            ):
                _publish_breaks(["slope,seed", "0.2,0"])
                with self.assertRaises(FileExistsError):
                    _publish_breaks(["replacement"])
                self.assertEqual(
                    (target / "breaks.csv").read_bytes(), b"slope,seed\n0.2,0\n"
                )

    def test_optional_archive(self) -> None:
        """Without a destination even serialization should be skipped."""
        with patch.dict(os.environ):
            os.environ.pop("TEST_UNDECLARED_OUTPUTS_DIR", None)
            _publish_breaks(["é"])
            os.environ["TEST_UNDECLARED_OUTPUTS_DIR"] = ""
            _publish_breaks(["é"])


class BreakTest(unittest.TestCase):
    def test_density_normalization(self) -> None:
        """Check normalization, segment boundaries, mixture and date inversion."""
        rows, _ = _series(2001, 0.2)
        design = _break_design()
        result = screen_break(design, rows)
        total = _fitted(rows) + result.log_e
        for split in (33, 187, 352):
            first, second = rows[:split], rows[split - 1 :]
            candidate = result.profile[split - 33]
            self.assertAlmostEqual(
                candidate.log_density,
                _predictive(first) + _predictive(second),
                places=8,
            )
            self.assertAlmostEqual(
                candidate.log_e,
                total - _fitted(first) - _fitted(second),
                places=8,
            )
        mixture = log(
            fsum(exp(c.log_density - total) for c in result.profile)
            / len(result.profile)
        )
        self.assertAlmostEqual(mixture, 0.0, places=8)
        degenerate = tuple(
            (i, 0.0, y) if i < 33 else (i, x, y) for i, x, y in rows
        )
        with self.assertRaises(ValueError):
            screen_break(design, degenerate)

    def test_blind_scan(self) -> None:
        """Distinguish strong sign reversals from constant correlated innovations."""
        design = _break_design()
        archive = ["slope,seed,date,log_e,alert,peak,retained,covered"]
        for slope, trials in ((0.0, 2000), (1.5, 100), (0.2, 100)):
            alerts = misses = total_width = 0
            errors: list[int] = []
            for seed in range(trials):
                rows, date = _series(seed, slope)
                result = screen_break(design, rows)
                self.assertEqual(len(result.profile), 320)
                width = len(result.retained_times)
                total_width += width
                covered = date in result.retained_times if slope else None
                archive.append(
                    f"{slope},{seed},{date if slope else None},{result.log_e},{result.reject_constant},{result.peak_time},{width},{covered}"
                )
                if result.reject_constant:
                    alerts += 1
                    errors.append(abs(result.peak_time - date))
                if covered is False:
                    misses += 1
            print(
                "break screen",
                slope,
                trials,
                alerts,
                misses,
                sum(errors) if slope else None,
                total_width / trials,
            )
            if slope == 1.5:
                self.assertGreaterEqual(alerts, 90)
                self.assertLessEqual(sum(errors), 5 * alerts)
            if not slope:
                self.assertLessEqual(alerts, 100)

        _publish_breaks(archive)

    def test_exposed_switches(self) -> None:
        """Replay the historical sign and direction fixtures separately."""
        for seed in (41, 42, 43):
            for reverse in (False, True):
                result = screen_break(
                    _break_design(), _observations(seed, reverse=reverse)
                )
                print(
                    "historical break",
                    seed,
                    reverse,
                    result.reject_constant,
                    result.peak_time,
                    192 in result.retained_times,
                    len(result.retained_times),
                )
                self.assertEqual(len(result.profile), 320)

    def test_lag_and_clock(self) -> None:
        """A renamed clock cannot change any score, including boundary scores."""
        rows = _observations()
        design = _break_design()
        original = screen_break(design, rows)
        shifted = screen_break(
            design.model_copy(update={"step": 4}),
            tuple((4 * i - 3, x, y) for i, x, y in rows),
        )
        self.assertTrue(original.reject_constant)
        self.assertIn(192, original.retained_times)
        self.assertEqual(
            (original.profile[0].time, original.profile[-1].time), (33, 352)
        )
        self.assertEqual(4 * original.peak_time - 3, shifted.peak_time)
        self.assertEqual(original.log_e, shifted.log_e)
        self.assertEqual(
            tuple(4 * t - 3 for t in original.retained_times),
            shifted.retained_times,
        )
        for field in ("gaussian_var_one", "exogenous_timing", "fixed_horizon"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                screen_break(design.model_copy(update={field: False}), rows)
        for sample in (rows[:300] + rows[301:], rows * 2):
            with self.assertRaises(ValueError):
                screen_break(design, sample)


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
