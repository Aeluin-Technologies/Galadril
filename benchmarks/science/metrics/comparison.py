"""Reproducible paired comparisons over independent evaluation blocks."""

from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite
from random import Random
from statistics import fmean, quantiles

from science.metrics.relations import aligned_units


@dataclass(frozen=True)
class Comparison:
    """Candidate minus reference with a central 95% bootstrap interval."""

    n: int
    seed: int
    draws: int
    mean: float
    lower: float
    upper: float


def paired(
    truth: Mapping[str, float],
    candidate: Mapping[str, float],
    *,
    seed: int,
    draws: int = 2000,
) -> Comparison:
    """Resample independent blocks, retaining each pair of method scores.

    Each block has equal weight. Supply one score per recording, scenario or
    basin according to the predeclared sampling design.
    """
    aligned_units(truth, candidate)
    n = len(truth)
    if n < 2 or not 100 <= draws <= 100_000 or n * draws > 10_000_000:
        raise ValueError("Unsupported bootstrap size")
    differences = [candidate[key] - truth[key] for key in sorted(truth)]
    if not all(map(isfinite, differences)):
        raise ValueError("Nonfinite paired difference")
    # Inclusive interpolation multiplies endpoints by integers up to 40.
    # Scale before resampling so that both sums and quantiles remain finite.
    scale = max(map(abs, differences)) or 1.0
    scaled = [difference / scale for difference in differences]
    rng = Random(seed)
    means = [fmean(rng.choices(scaled, k=n)) for _ in range(draws)]
    percentiles = quantiles(means, n=40, method="inclusive")
    return Comparison(
        n,
        seed,
        draws,
        fmean(scaled) * scale,
        percentiles[0] * scale,
        percentiles[-1] * scale,
    )
