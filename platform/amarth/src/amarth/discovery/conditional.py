"""Private fixed-horizon conditional Gaussian test for a changing lag response."""

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from amarth.discovery.breaks import BreakDesign
from amarth.discovery.temporal import Sample, prepare_series

type _Array = NDArray[np.float64]
_DRAWS = 399
_MARGIN = 16


@dataclass(frozen=True)
class ConditionalScreen:
    """Conditional rank evidence for a predeclared ordered pair.

    The first odd tick in the maximizing right segment is descriptive.
    Neither its location nor the alarm identifies a causal mechanism.
    """

    design: BreakDesign
    seed: int
    start: int
    observations: int
    peak_time: int
    statistic: float
    probability: float

    @property
    def reject_constant(self) -> bool:
        """Test one fixed horizon at level 0.05, with ties against rejection."""
        return self.probability <= 0.05


def rank_probability(observed: float, simulated: tuple[float, ...]) -> float:
    """Return a conservative upper-tail Monte Carlo p-value.

    Require 399 reference maxima and the observed maximum in [0,1].
    Their joint law under the null must be exchangeable. Reject invalid
    scores or replication counts with ValueError.
    """
    if (
        len(simulated) != _DRAWS
        or not (0 <= observed <= 1)
        or any(not 0 <= value <= 1 for value in simulated)
    ):
        raise ValueError("Invalid conditional reference scores")
    return (1 + sum(value >= observed for value in simulated)) / (_DRAWS + 1)


def _directions(values: _Array, basis: _Array) -> _Array:
    """Remove the six common regressors and discard scale on every row."""
    residual = values - (values @ basis) @ basis.T
    sizes = np.linalg.norm(residual, axis=1, keepdims=True)
    if np.any(sizes <= 1e-10 * np.linalg.norm(values, axis=1, keepdims=True)):
        raise ValueError("Degenerate conditional direction")
    return residual / sizes


def _scan(data: _Array, seed: int) -> tuple[int, float, float]:
    # The unpaired final tick of an even-length tape has no right neighbor.
    previous = data[:-2:2]
    current = data[1:-1:2]
    following = data[2::2]
    m = len(current)
    design = np.column_stack((np.ones(m), previous, current[:, 0], following))
    basis, singular, _ = np.linalg.svd(design, full_matrices=False)
    if singular.item(-1) <= 1e-8 * singular.item(0):
        raise ValueError("Unstable conditional design")

    cuts = np.arange(_MARGIN, m - _MARGIN + 1)
    weights = (np.arange(m) < cuts[:, None]) * (previous[:, 0] - current[:, 0])
    draws = np.random.default_rng(seed).standard_normal((_DRAWS, m))
    responses = np.vstack((current[:, 1], draws))
    scores = np.abs(
        _directions(responses, basis) @ _directions(weights, basis).T
    )
    maxima = np.asarray(scores.max(axis=1), dtype=np.float64)
    observed = maxima.item(0)
    probability = rank_probability(
        observed, tuple(maxima.item(i) for i in range(1, len(maxima)))
    )
    return _MARGIN + int(np.argmax(scores[0:1])), observed, probability


def conditional_break(
    design: BreakDesign, sample: Sample, *, seed: int
) -> ConditionalScreen:
    """Test constancy of one bivariate Gaussian VAR(1) transition law.

    Register X then Y, the horizon and an independent 63-bit draw seed
    before inspecting data. Given X and even Y, interior odd Y have an
    affine conditional mean and independent equal-variance Gaussian errors
    under the null. The standardized residual direction therefore admits
    exact conditional simulation in real arithmetic. Every draw repeats
    the entire date scan. Do not select among seeds, directions or tests.

    Raises:
        ValueError: Unsupported horizon, grid, design, seed or numeric fit.
    """
    design = BreakDesign.model_validate(design)
    if len(sample) > 512 or type(seed) is not int or not 0 <= seed < 2**63:
        raise ValueError("Unsupported conditional horizon or seed")
    rows, _ = prepare_series(sample, design.step)
    data = np.asarray([(x, y) for _, x, y in rows], dtype=np.float64)
    try:
        with np.errstate(over="raise", divide="raise", invalid="raise"):
            cut, statistic, probability = _scan(data, seed)
    except (FloatingPointError, np.linalg.LinAlgError) as error:
        raise ValueError("Unstable conditional score") from error
    return ConditionalScreen(
        design,
        seed,
        rows[0][0],
        len(rows),
        rows[2 * cut + 1][0],
        statistic,
        probability,
    )
