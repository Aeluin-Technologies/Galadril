"""Only the official MILP backend optimizes the finite verification budget."""

from importlib import import_module
from importlib.metadata import version
from math import isclose
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, FiniteFloat, TypeAdapter


class Unverified(Exception):
    """The solver did not return a usable optimum within the protocol."""


@runtime_checkable
class _Scipy(Protocol):
    def Bounds(self, lb: float, ub: float, /) -> object: ...

    def LinearConstraint(
        self, matrix: list[list[int]], low: float, /
    ) -> object: ...

    def milp(
        self,
        costs: list[int],
        /,
        *,
        integrality: int,
        bounds: object,
        constraints: object,
        options: dict[str, float],
    ) -> object: ...


@runtime_checkable
class _Vector(Protocol):
    def tolist(self) -> object: ...


class _Result(BaseModel):
    """Read the fields from OptimizeResult's mapping, not dynamic attributes."""

    model_config = ConfigDict(
        strict=True, frozen=True, hide_input_in_errors=True
    )
    status: int
    success: bool
    x: object
    fun: FiniteFloat
    mip_gap: FiniteFloat
    mip_dual_bound: FiniteFloat


def _verify(width: int, masks: tuple[int, ...], raw: object) -> tuple[int, ...]:
    try:
        result = _Result.model_validate(raw, strict=True)
    except ValueError as exc:
        raise Unverified("Missing solver evidence") from exc
    if result.status != 0 or not result.success:
        raise Unverified("Optimal status unavailable")
    if not isinstance(result.x, _Vector):
        raise Unverified("Missing primal solution")
    try:
        values = TypeAdapter(list[FiniteFloat]).validate_python(
            result.x.tolist(), strict=True
        )
    except ValueError as exc:
        raise Unverified("Invalid solver receipt") from exc
    if len(values) != width or any(
        abs(v - round(v)) > 1e-8 or round(v) not in (0, 1) for v in values
    ):
        raise Unverified("Nonbinary solution")
    selected = tuple(i for i, v in enumerate(values) if round(v))
    cover = sum(1 << p for p in selected)
    if (
        result.mip_gap != 0
        or not all(
            isclose(v, len(selected), abs_tol=1e-8, rel_tol=0)
            for v in (result.fun, result.mip_dual_bound)
        )
        or any(not mask & cover for mask in masks)
    ):
        raise Unverified("Inconsistent optimality or feasibility evidence")
    return selected


def solve(width: int, masks: tuple[int, ...]) -> tuple[int, ...]:
    """Minimize the number of positions hitting all nonempty difference sets.

    HiGHS supplies the optimality claim. Check its evidence and feasibility
    separately. Ordered columns refer to the unchanged, private roster.
    """
    if (
        not 1 <= width <= 24
        or len(masks) > 8128
        or any(not 0 < m < 1 << width for m in masks)
    ):
        raise ValueError("Invalid coverage instance")
    if not masks:
        return ()
    backend = import_module("scipy.optimize")
    if version("scipy") != "1.18.1" or not isinstance(backend, _Scipy):
        raise Unverified("Unapproved solver")
    rows = [
        [(mask >> i) & 1 for i in range(width)] for mask in sorted(set(masks))
    ]
    result = backend.milp(
        [1] * width,
        integrality=1,
        bounds=backend.Bounds(0.0, 1.0),
        constraints=backend.LinearConstraint(rows, 1.0),
        options={"mip_rel_gap": 0.0, "time_limit": 5.0},
    )
    return _verify(width, masks, result)
