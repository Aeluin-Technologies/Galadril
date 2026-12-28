"""Private fixed-horizon checks of the bivariate Gaussian transition law."""

from dataclasses import dataclass
from math import exp, fsum, isfinite, lgamma, log, pi
from typing import Self

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict, Field, model_validator

from amarth.discovery.temporal import Column, Sample, prepare_series

_MIN_TRANSITIONS = 32
_LOG_CUTOFF = log(20.0)
type _Array = NDArray[np.float64]


class BreakDesign(BaseModel):
    """Assume a Gaussian VAR(1) with zero or one exogenous break.

    Declare a fixed observation horizon, sampling units and scales before
    inspection. Innovations must be independent over time with a constant,
    positive definite covariance within each segment. No causal assumptions
    about instantaneous ordering or sufficiency are inferred.
    """

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        frozen=True,
        revalidate_instances="always",
        hide_input_in_errors=True,
    )
    columns: tuple[Column, Column]
    step: int = Field(gt=0)
    gaussian_var_one: bool
    exogenous_timing: bool
    fixed_horizon: bool

    @model_validator(mode="after")
    def admit(self) -> Self:
        """Reject undeclared assumptions or ambiguous measurement labels."""
        if len(set(self.columns)) < 2 or any(
            c != c.strip() for c in self.columns
        ):
            raise ValueError("Invalid column manifest")
        if not (
            self.gaussian_var_one
            and self.exogenous_timing
            and self.fixed_horizon
        ):
            raise ValueError("Unsupported transition design")
        return self


@dataclass(frozen=True)
class BreakCandidate:
    """First affected tick, split log density and evidence against this date."""

    time: int
    log_density: float
    log_e: float


@dataclass(frozen=True)
class BreakScreen:
    """Private retrospective evidence for a single fixed horizon.

    The no-change model and proposed dates belong to one confidence set.
    The highest density alone never suffices to report a change.
    """

    design: BreakDesign
    start: int
    observations: int
    log_e: float
    profile: tuple[BreakCandidate, ...]

    @property
    def reject_constant(self) -> bool:
        """Reject a constant conditional law at the fixed 5% threshold."""
        return self.log_e >= _LOG_CUTOFF

    @property
    def retained_times(self) -> tuple[int, ...]:
        """Keep all non-rejected dates, even if constancy is also compatible."""
        return tuple(c.time for c in self.profile if c.log_e < _LOG_CUTOFF)

    @property
    def peak_time(self) -> int:
        """Return the earliest density maximizer as a descriptive diagnostic."""
        return max(self.profile, key=lambda c: c.log_density).time


def _fitted(grams: _Array, counts: _Array) -> _Array:
    """Maximized log likelihood with unrestricted innovation covariance."""
    spectrum = np.linalg.eigvalsh(grams)
    if np.any(spectrum[:, 0] <= 1e-8 * spectrum[:, -1]):
        raise ValueError("Unstable segment design")
    # The final Cholesky block factors the residual cross-product after
    # profiling out the intercept and both lagged predictors.
    factors = np.linalg.cholesky(grams)
    log_volume = np.log(factors[:, 3, 3]) + np.log(factors[:, 4, 4])
    return -counts * (1 + log(2 * pi) + log_volume - np.log(counts))


def _integrated(grams: _Array, counts: _Array) -> _Array:
    """Integrate segment coefficients and covariance under a proper prior."""
    factors = np.linalg.cholesky(grams + np.eye(5))
    diagonal = np.log(np.diagonal(factors, axis1=1, axis2=2))
    # For two responses the multivariate gamma ratio reduces to
    # Gamma(n+2) / 2**n under the inverse Wishart(I, 3) prior.
    gamma = np.fromiter(
        (lgamma(counts.item(i) + 2) for i in range(len(counts))),
        dtype=np.float64,
    )
    return (
        gamma
        - counts * log(2 * pi)
        - 2 * diagonal[:, :3].sum(axis=1)
        - (counts + 3) * diagonal[:, 3:].sum(axis=1)
    )


def _score(rows: Sample, design: BreakDesign) -> BreakScreen:
    data = np.asarray([(x, y) for _, x, y in rows], dtype=np.float64)
    n = len(rows) - 1
    features = np.column_stack((np.ones(n), data[:-1], data[1:]))
    outer = features[:, :, None] * features[:, None, :]
    # Accumulate from each end to avoid subtracting two large nearby sums.
    forward = np.cumsum(outer, axis=0)
    backward = np.cumsum(outer[::-1], axis=0)
    cuts = np.arange(_MIN_TRANSITIONS, n - _MIN_TRANSITIONS + 1)
    grams = np.concatenate(
        (forward[cuts - 1], backward[n - cuts - 1], forward[-1:])
    )
    counts = np.asarray(np.concatenate((cuts, n - cuts, [n])), dtype=np.float64)
    fitted = _fitted(grams, counts)
    densities = _integrated(grams[:-1], counts[:-1])
    size = len(cuts)
    scores = densities[:size] + densities[size:]
    peak = float(np.max(scores))
    mixture = peak + log(
        fsum(exp(scores.item(i) - peak) for i in range(size)) / size
    )
    if not isfinite(mixture) or not np.isfinite(fitted).all():
        raise ValueError("Nonfinite transition score")
    profile = tuple(
        BreakCandidate(
            rows[k + 1][0],
            scores.item(i),
            mixture - fitted.item(i) - fitted.item(i + size),
        )
        for i, k in enumerate(range(_MIN_TRANSITIONS, n - _MIN_TRANSITIONS + 1))
    )
    return BreakScreen(
        design, rows[0][0], len(rows), mixture - fitted.item(-1), profile
    )


def screen_break(design: BreakDesign, sample: Sample) -> BreakScreen:
    """Scan all interior changes of a conditional distribution.

    Use 256 to 512 ordered, complete observations. Require at least 32
    transitions on each side. The first changed response still conditions
    on the last pre-change observation. Unsupported or unstable inputs raise
    ValueError. Any alarm requires independent investigation of its cause.
    """
    design = BreakDesign.model_validate(design)
    if len(sample) > 512:
        raise ValueError("Unsupported transition horizon")
    rows, _ = prepare_series(sample, design.step)
    try:
        with np.errstate(over="raise", divide="raise", invalid="raise"):
            return _score(rows, design)
    except (FloatingPointError, np.linalg.LinAlgError) as error:
        raise ValueError("Unstable transition score") from error
