"""Regression and abstention cases for the two offline temporal providers."""

import unittest
from unittest.mock import patch

import numpy as np
from amarth.discovery.temporal import (
    Design,
    Method,
    Sample,
    fit_temporal,
)
from numpy.typing import NDArray
from pydantic import TypeAdapter
from tigramite.pcmci import PCMCI


def _design(method: Method) -> Design:
    return Design(
        method=method,
        columns=("x", "y"),
        step=60,
        stationary=True,
        faithful=True,
        causal_markov=True,
        acyclic_within_tick=True,
        adequate_history=True,
        valid_serial_ci=True,
        selection_free=True,
        linear_gaussian=True,
        causal_sufficiency=method == "pcmci+",
    )


def _timed(raw: NDArray[np.float64]) -> Sample:
    rows = TypeAdapter(list[tuple[float, float]]).validate_python(raw.tolist())
    return tuple((tick * 60, x, y) for tick, (x, y) in enumerate(rows))


def _sample(seed: int, *, burn_in: bool = True) -> Sample:
    data = np.random.default_rng(seed).normal(
        size=(2304 if burn_in else 500, 2)
    )
    for t in range(2, len(data)):
        data[t, 0] += 0.5 * data[t - 1, 0]
        data[t, 1] += (
            0.8 * data[t - 1, 0] - 0.7 * data[t - 2, 0] + 0.6 * data[t, 0]
        )
    rows = data[256:] if burn_in else data
    return _timed(rows)


class TemporalTest(unittest.TestCase):
    def test_inconsistent_worker_evidence(self) -> None:
        """Mutate one provider field at a time after the study admission check."""
        sample = _sample(42, burn_in=False)
        design = _design("pcmci+")
        for case in (
            "probability",
            "statistic",
            "triple",
            "separator",
            "placeholder",
        ):
            p = np.ones((2, 2, 3))
            v = np.zeros_like(p)
            logs: dict[tuple[tuple[int, int], int], list[tuple[int, int]]] = {
                ((i, -k), j): []
                for i in range(2)
                for j in range(2)
                for k in range(3)
            }
            if case == "probability":
                p[0, 1, 0] = 0.3
            if case == "statistic":
                v[1, 0, 0] = 0.2
            if case == "separator":
                logs[((0, -1), 1)] = [(1, 0)]
            if case == "placeholder":
                p[0, 0, 0] = 0.05
            raw: dict[str, object] = {
                "graph": np.full((2, 2, 3), "", dtype="U3"),
                "p_matrix": p,
                "val_matrix": v,
                "sepsets": logs,
                "ambiguous_triples": [((0, 0), 0, 0)]
                if case == "triple"
                else [],
                "conf_matrix": None,
            }
            with (
                self.subTest(case=case),
                patch.object(PCMCI, "run_pcmciplus", return_value=raw),
                self.assertRaises(ValueError),
            ):
                fit_temporal(design, sample)

    def test_locked_pcmciplus_frame(self) -> None:
        """Check the previous independent raw tensor fixture, including its misses."""
        result = fit_temporal(_design("pcmci+"), _sample(42, burn_in=False))
        cells = {(c.source, c.target, c.lag): c for c in result.cells}
        self.assertEqual(len(cells), 12)
        self.assertEqual(cells[0, 0, 0].evidence_kind, "placeholder")
        self.assertEqual(cells[0, 0, 1].evidence_kind, "pcmci_plus")
        self.assertEqual(cells[0, 1, 0].mark, "-->")
        self.assertEqual(cells[1, 0, 0].mark, "<--")
        self.assertEqual(cells[0, 1, 1].mark, "-->")
        self.assertEqual(cells[0, 1, 2].mark, "-->")
        self.assertEqual(cells[1, 1, 2].mark, "-->")
        self.assertEqual(cells[0, 0, 1].mark, "")
        np.testing.assert_allclose(
            [c.p_matrix for c in result.cells],
            [
                1.0,
                0.19435590530913824,
                0.737510297258593,
                1.220288317135862e-35,
                2.436988552895828e-40,
                5.581395334043954e-20,
                1.220288317135862e-35,
                0.9927694716039485,
                0.5460019671023277,
                1.0,
                0.17296343671953954,
                7.865153483216763e-07,
            ],
            atol=0,
            rtol=1e-10,
        )
        self.assertEqual(cells[0, 0, 1].separator, ((1, 0),))
        self.assertEqual(result.ambiguous_triples, ())

    def test_lagged_recovery(self) -> None:
        """Freeze prior failures for the 3-seed, 2,048-observation SCM."""
        truth = {(0, 0, 1), (0, 1, 1), (0, 1, 2)}
        for seed in (41, 42, 43):
            with self.subTest(seed=seed):
                result = fit_temporal(_design("pcmci+"), _sample(seed))
                selected = {
                    (c.source, c.target, c.lag)
                    for c in result.cells
                    if c.lag and c.mark
                }
                self.assertEqual(truth - selected, {(0, 0, 1)})
                self.assertEqual(selected - truth, set())

    def test_hidden_process(self) -> None:
        """Retain the experimental DPAG without inventing a separator trace."""
        values = np.random.default_rng(42).normal(size=(2304, 3))
        for i in range(1, len(values)):
            values[i, 0] += 0.6 * values[i - 1, 0] + values[i, 2]
            values[i, 1] += 0.7 * values[i - 1, 1] + values[i, 2]
        sample = _timed(values[256:, :2])
        result = fit_temporal(_design("lpcmci"), sample)
        self.assertEqual(len(result.cells), 12)
        self.assertIsNone(result.ambiguous_triples)
        self.assertEqual(result.cells[0].evidence_kind, "placeholder")
        self.assertEqual(result.cells[1].evidence_kind, "lpcmci_max")
        self.assertTrue(all(c.separator is None for c in result.cells))
        self.assertEqual(
            [
                c.mark
                for c in result.cells
                if not c.lag and c.source != c.target
            ],
            ["<->", "<->"],
        )

    def test_ineligible(self) -> None:
        """No automatic method switching, resampling, imputation or pooling."""
        design = _design("pcmci+")
        sample = _sample(42, burn_in=False)
        for field in ("causal_sufficiency", "stationary", "valid_serial_ci"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                fit_temporal(design.model_copy(update={field: False}), sample)
        for rows in (
            sample[:50],
            sample[:100] + sample[101:],
            sample[:100] + sample[99:],
            tuple(reversed(sample)),
            tuple((time, x, x) for time, x, _ in sample),
            ((0, float("nan"), 1.0),) + sample[1:],
        ):
            with self.assertRaises(ValueError):
                fit_temporal(design, rows)


if __name__ == "__main__":
    unittest.main()
