"""Size two stipulated normal alternatives independently of the trial results."""

import json
from importlib import import_module
from math import ceil, isfinite, sqrt
from typing import Protocol, runtime_checkable

from science.evidence import publish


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


def _cell(
    test: _IndependentTest, delta: float, variance: float
) -> dict[str, float]:
    effect = delta / sqrt(variance)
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
            raise ValueError("Invalid power")
        return float(value)

    root = test.solve_power(
        effect_size=effect,
        nobs1=None,
        alpha=alpha,
        power=target,
        ratio=1.0,
        alternative="two-sided",
    )
    if not isinstance(root, float) or not isfinite(root) or root <= 2:
        raise ValueError("Invalid group size")
    n = ceil(root)
    previous, attained = power(n - 1), power(n)
    if not previous < target <= attained:
        raise ValueError("Unverified integer power boundary")
    return {
        "delta": delta,
        "within_arm_variance": variance,
        "alpha": alpha,
        "power_at_64_per_arm": power(64),
        "target": target,
        "per_arm": n,
        "previous_power": previous,
        "power": attained,
    }


def _run() -> None:
    library = import_module("statsmodels.stats.power")
    if not isinstance(library, _Library):
        raise TypeError("Unavailable statsmodels power analysis")
    test = library.TTestIndPower()
    if not isinstance(test, _IndependentTest):
        raise TypeError("Unavailable independent groups test")
    rows = [_cell(test, 1.0, 2.0), _cell(test, 0.1, 1.01)]
    data = json.dumps(rows, allow_nan=False)
    publish("power.json", data.encode())
    print(data)


if __name__ == "__main__":
    _run()
