"""Descriptive diagnostics, kept separate from causal inference."""

from collections import defaultdict
from math import fsum, sqrt
from statistics import fmean

from amarth.decision_contract import (
    Arm,
    Calibration,
    Correction,
    DecisionProtocol,
    Effect,
    Forecast,
    Observation,
    Prediction,
    Rule,
)


def calibration(probability: float, hits: tuple[bool, ...]) -> Calibration:
    """Compare one fixed forecast to timely labels with a 95% Wilson interval."""
    n = len(hits)
    if n == 0:
        raise ValueError("No calibration observations")
    count = sum(hits)
    frequency = count / n
    z = 1.959963984540054
    weight = n + z**2
    center = (count + z**2 / 2) / weight
    radius = z * sqrt(count * (1 - frequency) + z**2 / 4) / weight
    lower = 0.0 if not count else max(0.0, center - radius)
    upper = 1.0 if count == n else min(1.0, center + radius)
    return Calibration(
        forecast=probability,
        frequency=frequency,
        brier=fmean((probability - y) ** 2 for y in hits),
        lower=lower,
        upper=upper,
        miscalibrated=not lower <= probability <= upper,
    )


def diagnostics(
    protocol: DecisionProtocol,
    forecasts: dict[tuple[str, Arm], Forecast],
    samples: tuple[Observation, ...],
) -> tuple[Prediction, ...]:
    """Estimate prediction errors on observed units only, by scope and arm."""
    groups: defaultdict[tuple[str, Arm], list[float]] = defaultdict(list)
    for row in samples:
        if row.value is not None and not row.late:
            groups[row.node, row.arm].append(row.value)
    results: list[Prediction] = []
    for key, values in sorted(groups.items()):
        node, arm = key
        m = forecasts[key]
        hits = tuple(protocol.success(v) for v in values)
        errors = [m.mean - v for v in values]
        results.append(
            Prediction(
                node=node,
                depth=m.depth,
                arm=arm,
                count=len(values),
                mean=fmean(values),
                forecast=m.mean,
                bias=fmean(errors),
                mae=fmean(map(abs, errors)),
                rmse=sqrt(fmean(e**2 for e in errors)),
                frequency=sum(hits) / len(hits),
                calibration=calibration(m.probability, hits)
                if m.probability is not None
                else None,
            )
        )
    return tuple(results)


def validation_gains(
    protocol: DecisionProtocol,
    forecasts: dict[tuple[str, Arm], Forecast],
    corrections: tuple[Correction, ...],
    samples: tuple[Observation, ...],
) -> tuple[float, float | None]:
    """Compare original and frozen model on identical new observations."""
    calibrated = {(c.node, c.arm): c for c in corrections}
    if (
        len(calibrated) != len(corrections)
        or forecasts.keys() != calibrated.keys()
    ):
        raise ValueError("Invalid correction supports")
    gains: list[float] = []
    brier: list[float] = []
    for row in samples:
        if row.value is None or row.late:
            raise ValueError("Incomplete evaluation")
        original = forecasts[row.node, row.arm]
        revised = calibrated[row.node, row.arm]
        gains.append(
            abs(row.value - original.mean) - abs(row.value - revised.mean)
        )
        if original.probability is not None and revised.probability is not None:
            y = protocol.success(row.value)
            brier.append(
                (original.probability - y) ** 2 - (revised.probability - y) ** 2
            )
    return fsum(gains) / len(gains), fmean(brier) if brier else None


def mechanism_gain(
    forecasts: dict[tuple[str, Arm], Forecast],
    rules: tuple[Rule, ...],
    effects: tuple[Effect, ...],
) -> float:
    """Compare old and frozen response contrasts against fresh trial estimates.

    This compares forecast losses against a noisy estimate. It does not
    establish a new causal graph or identify an individual counterfactual.
    """
    revised = {(rule.node, rule.context): rule.effect for rule in rules}
    gains: list[float] = []
    for c in effects:
        before = (
            forecasts[c.node, "chosen"].mean
            - forecasts[c.node, "reference"].mean
        )
        after = revised[c.node, c.context]
        gains.append(c.count * (abs(before - c.effect) - abs(after - c.effect)))
    return fsum(gains) / sum(c.count for c in effects)
