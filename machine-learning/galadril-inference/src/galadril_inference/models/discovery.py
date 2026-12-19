"""Domain-independent screens, conservative tests and explicitly conditional predictions."""

from abc import abstractmethod
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from itertools import pairwise
from math import exp, fsum, hypot, isfinite, log, nextafter, prod, sqrt
from pathlib import Path
from statistics import fmean, median
from sys import float_info

from galadril_inference.common.types import ModelMeta
from galadril_inference.partition.contracts import (
    Axis,
    Capabilities,
    Cell,
    Work,
)
from galadril_inference.partition.discovery import (
    Comparison,
    Detector,
    DiscoveryModel,
    Signal,
)

type _Parameters = Mapping[str, int | float | bool | str]
type _Rows = tuple[Mapping[str, Cell], ...]
_CAP = 1e6


def _scalar(value: object) -> float:
    """Reject booleans and unsafe magnitudes before any fitted arithmetic."""
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or abs(value) > 1e100
        or not isfinite(value)
    ):
        raise ValueError("Expected bounded numeric measurements")
    converted = float(value)
    if isinstance(value, int) and int(converted) != value:
        raise ValueError("Integer cannot be represented exactly in binary64")
    return converted


def _check(parameters: _Parameters, *names: str) -> None:
    if parameters.keys() - set(names):
        raise ValueError("Unsupported detector parameter")


def _cutoff(parameters: _Parameters, default: float) -> float:
    limit = _scalar(parameters.get("cutoff", default))
    if not 0 < limit < _CAP:
        raise ValueError("Invalid detection cutoff")
    return limit


def _sequence(work: Work) -> tuple[list[int], list[float]]:
    """Reduce duplicate ticks to their mean, independent of ingestion order."""
    value, tick = work.features
    by_tick: dict[int, list[float]] = defaultdict(list)
    for row in work.rows:
        t = row[tick]
        if type(t) is not int or abs(t) >= 2**53:
            raise ValueError("Expected integer detection ticks")
        by_tick[t].append(_scalar(row[value]))
    ticks = sorted(by_tick)
    return ticks, [fmean(by_tick[t]) for t in ticks]


def _ratio(numerator: float, denominator: float) -> float:
    """A positive contrast at zero noise saturates the diagnostic scale."""
    if numerator == 0:
        return 0.0
    return min(numerator / denominator, _CAP) if denominator > 0 else _CAP


def _concentration(
    values: list[float], groups: tuple[tuple[int, ...], ...]
) -> float:
    """Membership-weighted between-group to total sum of squares."""
    mean = fmean(values[i] for group in groups for i in group)
    total = fsum((values[i] - mean) ** 2 for group in groups for i in group)
    if total == 0:
        return 0.0
    between = fsum(
        len(group) * (fmean(values[i] for i in group) - mean) ** 2
        for group in groups
    )
    return min(1.0, between / total)


class _Screen(DiscoveryModel):
    """Discoverable versioned CPU algorithms with no learned artifacts."""

    scenario_safe = True

    def meta(self) -> ModelMeta:
        """Use the installed algorithm's fully qualified identity."""
        return ModelMeta(
            f"{type(self).__module__}.{type(self).__name__}", "1.0.0"
        )

    def capabilities(self) -> Capabilities:
        """Count each overlapping group independently against bounded work."""
        return Capabilities(
            overlap=True,
            max_nodes=128,
            reusable=True,
            refinement="response_concentration",
            composition="independent_evidence",
            uncertainty="none",
        )

    def rank_axis(
        self,
        axis: Axis,
        work: Work,
        groups: tuple[tuple[int, ...], ...],
        parameters: _Parameters,
    ) -> float:
        """Rank response contrasts after fixing the full comparison family."""
        if len(groups) < 2:
            return 0.0
        values = [_scalar(row[work.features[0]]) for row in work.rows]
        eligible = len({i for group in groups for i in group}) / len(values)
        return eligible * max(
            _concentration(channel, groups)
            for channel in self._channels(values, parameters)
        )

    def _channels(
        self, values: list[float], parameters: _Parameters
    ) -> Iterator[list[float]]:
        """Use raw between-group level variation as the baseline screen."""
        yield values

    def download(self, target_path: str) -> None:
        """Write an immutable algorithm marker into the artifact store."""
        Path(target_path, "algorithm").write_text(
            self.meta().name, encoding="utf-8"
        )

    def load(self, artifact_path: str) -> None:
        """Reject a marker for any other installed method."""
        if (
            Path(artifact_path, "algorithm").read_text(encoding="utf-8")
            != self.meta().name
        ):
            raise ValueError("Unexpected detection artifact")

    def cleanup(self) -> None:
        """These methods retain no state between comparisons."""

    @abstractmethod
    def detector(self, parameters: _Parameters) -> Detector:
        """Validate method parameters before the search."""


class RobustOutlier(_Screen):
    """Maximum absolute modified z score relative to a partition's median."""

    def _channels(
        self, values: list[float], parameters: _Parameters
    ) -> Iterator[list[float]]:
        center = median(values)
        deviations = [abs(v - center) for v in values]
        mad = median(deviations)
        limit = _cutoff(parameters, 3.5)
        yield [
            float(_ratio(0.6744897501960817 * d, mad) > limit)
            for d in deviations
        ]
        yield deviations

    def detector(self, parameters: _Parameters) -> Detector:
        """Declare a robust screen with no inferential interpretation."""
        _check(parameters, "cutoff")
        _cutoff(parameters, 3.5)
        return Detector(
            roles=("measurement",),
            defaults={"cutoff": 3.5},
            method="maximum_modified_z",
            evaluation="flagged_fraction_and_peak",
            assumptions="One comparable numeric measurement per row. Threshold is heuristic. Nonzero deviation at zero MAD saturates at 1e6.",
            min_rows=8,
            min_reference=0,
            kind="score",
            phenomenon="anomaly",
        )

    def compare(self, comparison: Comparison) -> Signal:
        """Identify the most extreme observation and count cutoff exceedances."""
        (feature,) = comparison.work.features
        samples = [_scalar(row[feature]) for row in comparison.work.rows]
        center = median(samples)
        deviations = [abs(v - center) for v in samples]
        mad = median(deviations)
        limit = _cutoff(comparison.parameters, 3.5)
        scores = [_ratio(0.6744897501960817 * d, mad) for d in deviations]
        score = max(scores)
        extreme = max(samples, key=lambda v: (abs(v - center), v))
        return Signal(
            value=score,
            threshold=limit,
            priority=score,
            active=score > limit,
            evidence={
                "median": center,
                "mad": mad,
                "peak": extreme,
                "flagged": float(sum(s > limit for s in scores)),
                "n": float(len(samples)),
            },
        )


@dataclass(frozen=True, slots=True)
class _Fit:
    slope: float
    error: float


def _fits(ticks: list[int], values: list[float]) -> Iterator[_Fit]:
    """All prefix slopes and standard errors by centered one-pass updates."""
    u = v = xx = xy = yy = 0.0
    for n, (tick, value) in enumerate(zip(ticks, values, strict=True), start=1):
        x = tick - ticks[0]
        y = value - values[0]
        dx, dy = x - u, y - v
        u += dx / n
        v += dy / n
        xx += dx * (x - u)
        xy += dx * (y - v)
        yy += dy * (y - v)
        if n >= 4:
            slope = xy / xx
            residual = max(0.0, yy - xy * slope)
            yield _Fit(slope, sqrt(residual / (n - 2) / xx))


class SlopeBreak(_Screen):
    """Scan all interior two-line fits with four or more distinct ticks per side."""

    def detector(self, parameters: _Parameters) -> Detector:
        """The selected maximum is a score, without a post-selection p-value."""
        _check(parameters, "cutoff")
        _cutoff(parameters, 3.0)
        return Detector(
            roles=("measurement", "tick"),
            defaults={"cutoff": 3.0},
            method="segmented_ols_scan",
            evaluation="peak_slope_contrast",
            assumptions="Ordered tick means. Piecewise linear trends, residual errors used only for scaling. The scan is exploratory. The score saturates at 1e6.",
            min_rows=8,
            min_reference=0,
            kind="score",
            phenomenon="trend_break",
        )

    def compare(self, comparison: Comparison) -> Signal | None:
        """Maximize standardized slope contrast across candidate splits."""
        ticks, values = _sequence(comparison.work)
        if len(ticks) < 8:
            return None
        right = list(_fits(ticks[::-1], values[::-1]))
        left = _fits(ticks, values)
        best = None
        for split, first in enumerate(left, start=4):
            if split > len(ticks) - 4:
                break
            second = right[len(ticks) - split - 4]
            change = second.slope - first.slope
            noise = hypot(first.error, second.error)
            score = _ratio(abs(change), noise)
            if abs(change) <= 1e-12 * max(abs(first.slope), abs(second.slope)):
                score = 0.0
            if best is None or score > best[0]:
                best = score, split, first.slope, second.slope, change, noise
        if best is None:
            return None
        score, split, before, after, change, noise = best
        cutoff = _cutoff(comparison.parameters, 3.0)
        return Signal(
            value=score,
            threshold=cutoff,
            active=score > cutoff,
            priority=score,
            evidence={
                "break_tick": float(ticks[split]),
                "before": before,
                "after": after,
                "change": change,
                "scale": noise,
                "ticks": float(len(ticks)),
                "candidates": float(len(ticks) - 7),
            },
        )


def _samples(comparison: Comparison) -> tuple[list[float], list[float]]:
    (feature,) = comparison.work.features

    def collect(rows: _Rows) -> list[float]:
        return [_scalar(row[feature]) for row in rows]

    return collect(comparison.work.rows), collect(comparison.reference)


def _bound(
    comparison: Comparison,
    distance: float,
    squared_scale: float,
    factor: float,
    evidence: dict[str, float],
) -> Signal:
    """Invert the finite-sample upper bound at the family-adjusted level."""
    adjusted_limit = sqrt(
        (log(factor * comparison.family_size) - log(comparison.alpha)) / 2
    ) * sqrt(squared_scale)
    p_value = max(
        float_info.min, min(1.0, factor * exp(-2 * distance**2 / squared_scale))
    )
    return Signal(
        value=distance,
        threshold=adjusted_limit,
        active=distance >= adjusted_limit,
        priority=distance / adjusted_limit,
        p_value=p_value,
        evidence=evidence,
    )


class DistributionShift(_Screen):
    """Two-sample empirical CDF distance with a DKW union-bound p-value."""

    def _channels(
        self, values: list[float], parameters: _Parameters
    ) -> Iterator[list[float]]:
        ordered = sorted(values)
        for quartile in (1, 2, 3):
            level = ordered[quartile * len(values) // 4]
            yield [float(v <= level) for v in values]

    def detector(self, parameters: _Parameters) -> Detector:
        """The reference is the disjoint complement within the same parent."""
        _check(parameters)
        return Detector(
            roles=("measurement",),
            defaults={},
            method="ks_two_sample_dkw",
            evaluation="two_sided_dkw_upper_bound",
            assumptions="IID observations within each sample, same CDF under the null. Predefined groups independent of outcomes under the null. Direction is relative to the parent complement.",
            min_rows=8,
            min_reference=8,
            kind="test",
            phenomenon="distribution_shift",
        )

    def compare(self, comparison: Comparison) -> Signal:
        """Evaluate both empirical CDFs at the union of jumps, including ties."""
        sample, reference = _samples(comparison)
        sample.sort()
        reference.sort()
        n, m = len(sample), len(reference)
        tick, delta = max(
            (
                (
                    x,
                    bisect_right(sample, x) / n
                    - bisect_right(reference, x) / m,
                )
                for x in sorted(set(sample + reference))
            ),
            key=lambda pair: abs(pair[1]),
        )
        return _bound(
            comparison,
            abs(delta),
            (1 / sqrt(n) + 1 / sqrt(m)) ** 2,
            4,
            {"n": float(n), "m": float(m), "location": tick, "cdf_gap": delta},
        )


class GroupDisparity(_Screen):
    """Compare exceedance rates against disjoint peers by Hoeffding's inequality."""

    def _channels(
        self, values: list[float], parameters: _Parameters
    ) -> Iterator[list[float]]:
        threshold = _scalar(parameters.get("threshold", 0.0))
        yield [float(v > threshold) for v in values]

    def detector(self, parameters: _Parameters) -> Detector:
        """Strict exceedance of a predeclared threshold defines a binary event."""
        _check(parameters, "threshold")
        _scalar(parameters.get("threshold", 0.0))
        return Detector(
            roles=("measurement",),
            defaults={"threshold": 0.0},
            method="rate_gap_hoeffding",
            evaluation="two_sided_hoeffding_upper_bound",
            assumptions="Independent binary indicators, equal expected rates under the null. Group membership and the event threshold must be fixed independently of responses.",
            min_rows=8,
            min_reference=8,
            kind="test",
            phenomenon="disparity",
        )

    def compare(self, comparison: Comparison) -> Signal:
        """Scale the observed rate gap by both sample sizes."""
        sample, reference = _samples(comparison)
        threshold = _scalar(comparison.parameters.get("threshold", 0.0))
        n, m = len(sample), len(reference)
        group = sum(v > threshold for v in sample) / n
        peers = sum(v > threshold for v in reference) / m
        return _bound(
            comparison,
            abs(group - peers),
            1 / n + 1 / m,
            2,
            {
                "n": float(n),
                "m": float(m),
                "level": threshold,
                "rate": group,
                "peer_rate": peers,
                "gap": group - peers,
            },
        )


def _event_probability(a: int, b: int, horizon: int) -> float:
    """Round down to preserve comparisons against every binary64 cutoff."""
    denominator = prod(range(a + b, a + b + horizon))
    numerator = denominator - prod(range(b, b + horizon))
    rounded = numerator / denominator
    top, bottom = rounded.as_integer_ratio()
    if top * denominator > numerator * bottom:
        return nextafter(rounded, 0.0)
    return rounded


class ThresholdForecast(_Screen):
    """Beta-Bernoulli forecast of at least one future threshold event."""

    def _channels(
        self, values: list[float], parameters: _Parameters
    ) -> Iterator[list[float]]:
        threshold = _scalar(parameters.get("threshold", 0.0))
        above = parameters.get("direction", "above") == "above"
        yield [float(v > threshold if above else v < threshold) for v in values]

    def detector(self, parameters: _Parameters) -> Detector:
        """The caller assigns meaning to the event before seeing outcomes."""
        _check(
            parameters, "threshold", "horizon", "cutoff", "direction", "event"
        )
        _scalar(parameters.get("threshold", 0.0))
        horizon = _scalar(parameters.get("horizon", 1.0))
        event = parameters.get("event", "risk")
        if (
            not horizon.is_integer()
            or not 1 <= horizon <= 128
            or _cutoff(parameters, 0.8) > 1
            or parameters.get("direction", "above") not in {"above", "below"}
            or event not in ("risk", "opportunity")
        ):
            raise ValueError("Invalid event prediction parameters")
        return Detector(
            roles=("measurement", "tick"),
            defaults={
                "threshold": 0.0,
                "cutoff": 0.8,
                "horizon": 1.0,
                "direction": "above",
                "event": "risk",
            },
            method="beta_bernoulli_event",
            evaluation="posterior_predictive_any_event",
            assumptions="Regular tick means. Conditionally IID Bernoulli events with constant unknown probability and Beta(1,1) prior. No drift, seasonality or serial dependence. Calibration not established.",
            min_rows=8,
            min_reference=0,
            kind="prediction",
            phenomenon=str(event),
        )

    def compare(self, comparison: Comparison) -> Signal | None:
        """Integrate over the posterior event rate for the requested horizon."""
        ticks, values = _sequence(comparison.work)
        if len(ticks) < 8:
            return None
        step = ticks[1] - ticks[0]
        if any(b - a != step for a, b in pairwise(ticks)):
            return None
        parameters = comparison.parameters
        horizon = int(_scalar(parameters.get("horizon", 1.0)))
        until = ticks[-1] + step * horizon
        if abs(until) >= 2**53:
            raise ValueError("Unsafe prediction horizon")
        threshold = _scalar(parameters.get("threshold", 0.0))
        cutoff = _cutoff(parameters, 0.8)
        above = parameters.get("direction", "above") == "above"
        events = sum(
            (v > threshold if above else v < threshold) for v in values
        )
        a, b = 1 + events, 1 + len(values) - events
        probability = _event_probability(a, b, horizon)
        return Signal(
            value=probability,
            threshold=cutoff,
            active=probability >= cutoff,
            probability=probability,
            priority=probability,
            evidence={
                "level": threshold,
                "above": float(above),
                "events": float(events),
                "n": float(len(values)),
                "origin": float(ticks[-1]),
                "step": float(step),
                "horizon": float(horizon),
                "until": float(until),
                "posterior_rate": a / (a + b),
            },
        )
