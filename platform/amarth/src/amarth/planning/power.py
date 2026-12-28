"""Pinned statsmodels adapter for one balanced two-sample mean test."""

from importlib import import_module
from importlib.metadata import version
from math import ceil, isfinite, sqrt
from typing import Protocol, runtime_checkable

from amarth.planning.proposal import Boundary


@runtime_checkable
class _Library(Protocol):
    def TTestIndPower(self) -> object: ...


@runtime_checkable
class _IndependentTest(Protocol):
    def power(
        self,
        *,
        effect_size: float,
        nobs1: int,
        alpha: float,
        ratio: float,
        alternative: str,
    ) -> object: ...

    def solve_power(
        self,
        *,
        effect_size: float,
        nobs1: None,
        alpha: float,
        power: float,
        ratio: float,
        alternative: str,
    ) -> object: ...


def independent_groups(delta: float, variance: float) -> Boundary:
    """Round the official solution only when both integer powers certify it."""
    if not (
        0 < delta and isfinite(delta) and 0 < variance and isfinite(variance)
    ):
        raise ValueError("Unsupported power design")
    effect = delta / sqrt(variance)
    if not isfinite(effect) or effect <= 0:
        raise ValueError("Unsupported standardized effect")
    if version("statsmodels") != "0.15.0":
        raise ValueError("Unsupported power provider")
    library = import_module("statsmodels.stats.power")
    if not isinstance(library, _Library):
        raise TypeError("Unavailable statsmodels power analysis")
    test = library.TTestIndPower()
    if not isinstance(test, _IndependentTest):
        raise TypeError("Unavailable independent groups test")
    alpha, target = 0.05, 0.8

    def power(n: int) -> float:
        value = test.power(
            effect_size=effect,
            nobs1=n,
            alpha=alpha,
            ratio=1.0,
            alternative="two-sided",
        )
        if not isinstance(value, float) or not 0 <= value <= 1:
            raise ValueError("Unsupported numerical power result")
        return float(value)

    if power(2) >= target:
        raise ValueError("Unsupported minimum sample size")
    root = test.solve_power(
        effect_size=effect,
        nobs1=None,
        alpha=alpha,
        power=target,
        ratio=1.0,
        alternative="two-sided",
    )
    if (
        not isinstance(root, float)
        or not isfinite(root)
        or not 2 < root <= 2**53 - 1
    ):
        raise ValueError("Unsupported group size")
    n = ceil(root)
    previous, attained = power(n - 1), power(n)
    if not previous < target <= attained:
        raise ValueError("Unverified integer power boundary")
    return Boundary(
        n, previous, attained, "statsmodels/0.15.0/TTestIndPower", alpha, target
    )
