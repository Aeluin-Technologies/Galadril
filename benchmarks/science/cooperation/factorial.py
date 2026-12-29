"""Paired effects of information channels on bounded allocation loss."""

from collections.abc import Mapping, Sequence
from math import log, sqrt
from statistics import fmean, variance

from science.metrics import Comparison
from science.metrics import paired as resample

ARMS: tuple[str, ...] = ("A", "AG", "AE", "AL", "AGE", "AGL", "AEL", "AGEL")
_CHANNELS = ("G", "E", "L", "GE", "GL", "EL", "GEL")


def contrasts(losses: Mapping[str, float]) -> dict[str, float]:
    """Return differences of success scores, averaging over untouched bits.

    One mapping represents an entire environment. Every eligible failure
    must already have loss one. A missing arm invalidates the experiment.
    """
    if set(losses) != set(ARMS) or not all(
        0 <= v <= 1 for v in losses.values()
    ):
        raise ValueError("Expected eight bounded losses")
    values = {"full": losses["A"] - losses["AGEL"]}
    for axes in _CHANNELS:
        signs = {arm: (-1) ** len(set(axes).difference(arm)) for arm in ARMS}
        values[axes] = fmean(
            signs[arm] * (1 - losses[arm]) for arm in ARMS
        ) * 2 ** len(axes)
        if len(axes) == 1:
            without = "AGEL".replace(axes, "")
            values["remove_" + axes] = losses[without] - losses["AGEL"]
    return values


def lower_bound(differences: Sequence[float]) -> float:
    """One-sided 95% empirical Bernstein bound for independent paired gains.

    Apply Maurer and Pontil (2009), Theorem 11 to (1 - gain) / 2.
    This is for the single registered diagonal comparison only.
    """
    n = len(differences)
    if n < 2 or not all(-1 <= v <= 1 for v in differences):
        raise ValueError("Expected paired differences on [-1, 1]")
    factor = log(40)
    return (
        fmean(differences)
        - sqrt(2 * variance(differences) * factor / n)
        - 14 * factor / (3 * (n - 1))
    )


def paired(
    rows: Sequence[Mapping[str, float]], *, seed: int
) -> dict[str, Comparison]:
    """Replay the same 10,000 environment draws for every descriptive axis."""
    if len(rows) < 2:
        raise ValueError("Insufficient independent environments")
    blocks = [contrasts(row) for row in rows]
    zero = {str(i): 0.0 for i in range(len(rows))}
    return {
        label: resample(
            zero,
            {str(i): block[label] for i, block in enumerate(blocks)},
            seed=seed,
            draws=10_000,
        )
        for label in blocks[0]
    }
