"""Grade fixed-design mean effects and independent individual predictions."""

from collections.abc import Sequence
from dataclasses import dataclass
from importlib import import_module
from math import isfinite
from statistics import fmean, stdev
from typing import Literal, Protocol, runtime_checkable

from science.metrics import forecast

type Bounds = tuple[float, float]


@dataclass(frozen=True, kw_only=True)
class Estimate:
    """An affine contrast centered at the mean training modifier."""

    mean: float
    slope: float
    p: float | None
    interval: Bounds | None = None
    low: Bounds | None = None
    high: Bounds | None = None
    inference_errors: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isfinite(self.mean) or not isfinite(self.slope):
            raise ValueError("Nonfinite contrast")
        if self.p is not None and not 0 <= self.p <= 1:
            raise ValueError("Invalid probability")
        for pair in (self.interval, self.low, self.high):
            if pair is not None:
                lower, upper = pair
                if not all(map(isfinite, pair)) or lower > upper:
                    raise ValueError("Invalid interval")

    def predict(self, x: Sequence[float], *, center: float) -> list[float]:
        """Evaluate the scalar linear model recovered from the public result."""
        return [self.mean + self.slope * (v - center) for v in x]


@dataclass(frozen=True, kw_only=True)
class Score:
    """One graded point, preserving missing inference as missing."""

    estimate: Estimate
    mean_error: float
    slope_error: float
    pehe: float
    rejected: bool | None
    covered: bool | None
    low_covered: bool | None
    high_covered: bool | None


def _contains(bounds: Bounds | None, truth: float) -> bool | None:
    if bounds is None:
        return None
    lower, upper = bounds
    return lower <= truth <= upper


def grade(
    result: Estimate,
    effects: list[float],
    *,
    x: list[float],
    center: float,
    linear: bool,
) -> Score:
    """Use known unit effects only after the fit and predictions are frozen."""
    target = float(linear)
    mean = target * (1 + center)
    truth = [target * (1 + value) for value in x]
    return Score(
        estimate=result,
        mean_error=result.mean - mean,
        slope_error=result.slope - target,
        pehe=forecast(truth, effects).rmse,
        rejected=None if result.p is None else result.p < 0.05,
        covered=_contains(result.interval, mean),
        low_covered=_contains(result.low, 0.5 * target),
        high_covered=_contains(result.high, 1.5 * target),
    )


@dataclass(frozen=True, kw_only=True)
class Attempt:
    """Keep failures and refusals outside the loss denominator."""

    ns: int
    copy_ns: int = 0
    call_ns: int | None = None
    extraction_ns: int | None = None
    score: Score | None = None
    refusal: str | None = None
    error: str | None = None

    def __post_init__(self) -> None:
        statuses = (self.score, self.refusal, self.error)
        if self.ns < 0 or sum(s is not None for s in statuses) != 1:
            raise ValueError("Expected one outcome for this attempt")


@dataclass(frozen=True)
class Loss:
    """Descriptive errors over successful independent trials."""

    bias: float | None
    mae: float | None
    rmse: float | None
    standardized_bias: float | None


def losses(errors: list[float]) -> Loss:
    """A constant nonzero bias cannot be standardized at zero spread."""
    if not errors:
        return Loss(None, None, None, None)
    diagnostics = forecast([0.0] * len(errors), errors)
    bias = fmean(errors)
    scaled = None
    if len(errors) >= 2:
        spread = stdev(errors)
        if spread:
            scaled = abs(bias) / spread
        elif bias == 0:
            scaled = 0.0
    return Loss(bias, diagnostics.mae, diagnostics.rmse, scaled)


@runtime_checkable
class _Interval(Protocol):
    @property
    def low(self) -> float: ...
    @property
    def high(self) -> float: ...


@runtime_checkable
class _Binomial(Protocol):
    def proportion_ci(
        self, *, method: str, confidence_level: float
    ) -> object: ...


@runtime_checkable
class _Stats(Protocol):
    def binomtest(self, k: int, n: int) -> object: ...


@dataclass(frozen=True)
class Rate:
    """Count only replicates with the declared test or interval."""

    n: int
    events: int
    rate: float | None
    wilson95: Bounds | None


def _rate(values: Sequence[bool | None]) -> Rate:
    available = [v for v in values if v is not None]
    n = len(available)
    if not n:
        return Rate(0, 0, None, None)
    events = sum(available)
    return Rate(n, events, events / n, binomial_interval(events, n, "wilson"))


def binomial_interval(
    events: int, n: int, method: Literal["exact", "wilson"]
) -> Bounds:
    """Return a two-sided 95% SciPy interval for independent repetitions."""
    stats = import_module("scipy.stats")
    if not isinstance(stats, _Stats):
        raise TypeError("Unavailable binomial test")
    test = stats.binomtest(events, n)
    if not isinstance(test, _Binomial):
        raise TypeError("Unavailable proportion inference")
    interval = test.proportion_ci(method=method, confidence_level=0.95)
    if not isinstance(interval, _Interval):
        raise TypeError("Unavailable binomial interval")
    return float(interval.low), float(interval.high)


@dataclass(frozen=True, kw_only=True)
class Summary:
    """Path-specific descriptive losses and independent inference denominators."""

    planned: int
    accepted: int
    refusals: int
    errors: int
    mean: Loss
    slope: Loss
    pehe: float | None
    rejection: Rate
    coverage: Rate
    coverage_at_minus_half: Rate
    coverage_at_plus_half: Rate
    elapsed_ns: int
    copy_ns: int
    timed_calls: int
    call_ns: int
    extraction_ns: int
    inference_failures: int


def summarize(attempts: list[Attempt]) -> Summary:
    """Pool equal-size held-out panels by root mean squared unit error."""
    scores = [a.score for a in attempts if a.score is not None]
    return Summary(
        planned=len(attempts),
        accepted=len(scores),
        refusals=sum(a.refusal is not None for a in attempts),
        errors=sum(a.error is not None for a in attempts),
        mean=losses([s.mean_error for s in scores]),
        slope=losses([s.slope_error for s in scores]),
        pehe=losses([s.pehe for s in scores]).rmse,
        rejection=_rate([s.rejected for s in scores]),
        coverage=_rate([s.covered for s in scores]),
        coverage_at_minus_half=_rate([s.low_covered for s in scores]),
        coverage_at_plus_half=_rate([s.high_covered for s in scores]),
        elapsed_ns=sum(a.ns for a in attempts),
        copy_ns=sum(a.copy_ns for a in attempts),
        timed_calls=sum(a.call_ns is not None for a in attempts),
        call_ns=sum(a.call_ns for a in attempts if a.call_ns is not None),
        extraction_ns=sum(
            a.extraction_ns for a in attempts if a.extraction_ns is not None
        ),
        inference_failures=sum(
            bool(s.estimate.inference_errors) for s in scores
        ),
    )
