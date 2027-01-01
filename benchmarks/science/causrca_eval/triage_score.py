"""Scenario-weighted training and exact evaluation of review probabilities."""

from collections import defaultdict
from fractions import Fraction
from math import isclose

from amarth.knowledge.triage import review_shares
from pydantic import BaseModel, ConfigDict, Field

from science.causrca_eval import score

type Ranking = tuple[str, ...]
type Shares = tuple[Fraction, ...]


class Cell(BaseModel):
    """Separate average merit change from probability of strict improvement."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    scenarios: int = Field(ge=1, le=72)
    gain: Fraction = Field(ge=-1, le=1)
    rate: Fraction = Field(ge=0, le=1)


def merit(actual: Ranking, ranking: Ranking) -> Fraction:
    """Reconstruct exact AP@3 with a zero for each withheld ranking."""
    official = score(actual, ranking, 3)
    if official.ap is None:
        return Fraction()
    hits = [i for i, item in enumerate(ranking[:3], 1) if item in actual]
    ap = sum((Fraction(n, i) for n, i in enumerate(hits, 1)), Fraction()) / min(
        3, len(actual)
    )
    if not isclose(float(ap), official.ap, rel_tol=1e-14):
        raise ValueError("Inconsistent official AP")
    return ap


def estimate(samples: tuple[tuple[str, Fraction], ...]) -> Cell | None:
    """Weight contributing training scenarios equally within one stratum."""
    if not samples:
        return None
    groups: dict[str, list[Fraction]] = defaultdict(list)
    for scenario, gain in samples:
        if not scenario or not -1 <= gain <= 1:
            raise ValueError("Invalid training observation")
        groups[scenario].append(gain)
    delta, rate = Fraction(), Fraction()
    for scores in groups.values():
        delta += sum(scores, Fraction()) / len(scores)
        rate += Fraction(sum(x > 0 for x in scores), len(scores))
    n = len(groups)
    return Cell(scenarios=n, gain=delta / n, rate=rate / n)


def allocation(
    eligible: tuple[bool, ...],
    gains: tuple[Fraction | None, ...],
    capacity: int,
) -> dict[str, Shares]:
    """Pair a forecast plan with two uniform controls at identical spend."""
    if any(
        not ok and g is not None for ok, g in zip(eligible, gains, strict=True)
    ):
        raise ValueError("Ineligible review forecast")
    selected = review_shares(gains, capacity)
    spent = sum(selected, Fraction())

    def uniform(allowed: tuple[bool, ...]) -> Shares:
        count = sum(allowed)
        if spent.denominator != 1 or spent > count:
            raise ArithmeticError("Unmatched review budget")
        return tuple(spent / count if ok else Fraction() for ok in allowed)

    return dict(
        select=selected,
        uniform=uniform(eligible),
        positive=uniform(tuple(g is not None and g > 0 for g in gains)),
    )
