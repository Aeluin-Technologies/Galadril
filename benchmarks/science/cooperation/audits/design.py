"""Two-phase estimator independent of the pilot and hidden assignments."""

from dataclasses import dataclass
from hashlib import sha256
from math import fsum, isfinite
from random import Random
from statistics import fmean, variance

type Vector = tuple[float, ...]


@dataclass(frozen=True, slots=True)
class Verification:
    """One trusted binary allocation in the frozen roster order."""

    index: int
    assigned: int

    def __post_init__(self) -> None:
        if (
            type(self.index) is not int
            or self.index < 0
            or type(self.assigned) is not int
            or self.assigned not in (0, 1)
        ):
            raise ValueError("Invalid allocation verification")


@dataclass(frozen=True, slots=True)
class Estimate:
    """Design-corrected contrast and estimated audit-only variance."""

    value: float
    variance: float


def residuals(
    scores: Vector, outcomes: Vector, checks: tuple[Verification, ...]
) -> Vector:
    """Return observed correction terms under uniform sampling without replacement."""
    n = len(scores)
    indices = {v.index for v in checks}
    if (
        len(outcomes) != n
        or not 2 <= len(checks) == len(indices) <= n
        or max(indices) >= n
        or not all(0 <= p <= 1 for p in scores)
        or not all(map(isfinite, outcomes))
    ):
        raise ValueError("Incomplete panel or invalid audit")
    center = fmean(outcomes)
    return tuple(
        4
        * (v.assigned - scores[v.index])
        * (outcomes[v.index] - center)
        * n
        / (n - 1)
        for v in checks
    )


def estimate(
    scores: Vector, outcomes: Vector, checks: tuple[Verification, ...]
) -> Estimate:
    """Correct a fixed forecast using m of n independently verified positions.

    Raises:
        ValueError: If measurements, sample support or results are invalid.
    """
    correction = residuals(scores, outcomes, checks)
    n, m = len(scores), len(checks)
    center = fmean(outcomes)
    base = (
        4
        * fsum(
            (p - 0.5) * (y - center)
            for p, y in zip(scores, outcomes, strict=True)
        )
        / (n - 1)
    )
    value = base + fmean(correction)
    uncertainty = (1 - m / n) * variance(correction) / m
    if not isfinite(value) or not isfinite(uncertainty):
        raise ValueError("Nonfinite audit estimate")
    return Estimate(value, uncertainty)


type Checks = tuple[Verification, ...]


@dataclass(frozen=True, slots=True)
class Release:
    """Shared six-label receipt bound to one sealed development position."""

    seal: str
    source: str
    index: int
    checks: Checks

    def __post_init__(self) -> None:
        if not 0 <= self.index < 100 or tuple(
            v.index for v in self.checks
        ) != positions(self.index):
            raise ValueError("Incomplete or substituted confirmation sample")


def positions(index: int) -> tuple[int, ...]:
    """Draw a reproducible uniform subset without outcome-dependent retries."""
    seed = sha256(f"galadril/six/v1/{index}".encode("ascii")).digest()
    return tuple(sorted(Random(seed).sample(range(24), 6)))
