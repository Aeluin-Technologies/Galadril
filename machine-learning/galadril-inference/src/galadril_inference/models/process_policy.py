"""Validate object-centric evidence roles, resource windows and thresholds."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Self

from galadril_inference.partition.contracts import Parameter

_CORE = ("event", "activity", "objects", "end_ms")
_EXTRA = {
    "start_ms",
    "ready_ms",
    "resource",
    "cost_minor",
    "state",
    "object_ready_ms",
    "object_types",
    "qualifiers",
}
_MAX = (1 << 53) - 1


def text(value: object) -> str:
    """Reject ambiguous identity or missing evidence."""
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError("Invalid process label")
    return value


def integer(value: object) -> int:
    """Keep integer timestamps and currency amounts lossless through JSON."""
    if type(value) is not int or abs(value) > _MAX:
        raise ValueError("Expected exact process integer")
    return value


def _items(parameters: Mapping[str, Parameter], name: str) -> tuple[str, ...]:
    if name not in parameters:
        return ()
    items = tuple(
        text(item.strip()) for item in text(parameters[name]).split(",")
    )
    if len(set(items)) != len(items):
        raise ValueError("Duplicate process term")
    return items


def _arc(value: str) -> tuple[str, str]:
    left, right = value.split(">")
    return text(left.strip()), text(right.strip())


def _capacity(
    parameters: Mapping[str, Parameter], extra: tuple[str, ...]
) -> tuple[tuple[int, int] | None, int | None]:
    window = None
    if "window_start_ms" in parameters or "window_end_ms" in parameters:
        window = (
            integer(parameters.get("window_start_ms")),
            integer(parameters.get("window_end_ms")),
        )
        if window[1] <= window[0]:
            raise ValueError("Invalid observation interval")
    capacity = (
        integer(parameters["capacity"]) if "capacity" in parameters else None
    )
    if capacity is not None and (
        not window
        or not {"start_ms", "resource"} <= set(extra)
        or not 1 <= capacity <= 1000000
    ):
        raise ValueError("Capacity requires a window, intervals and resources")
    return window, capacity


def _utilization(
    parameters: Mapping[str, Parameter],
    window: tuple[int, int] | None,
    capacity: int | None,
) -> tuple[int | None, float]:
    horizon = (
        integer(parameters["horizon_ms"])
        if "horizon_ms" in parameters
        else None
    )
    if horizon is not None and (
        not capacity or not window or not 0 < horizon <= window[1] - window[0]
    ):
        raise ValueError("Invalid extrapolation horizon")
    limit = parameters.get("utilization_limit", 1.0)
    if (
        isinstance(limit, (bool, str))
        or not 0 < limit <= 1
        or ("utilization_limit" in parameters and not capacity)
    ):
        raise ValueError("Invalid utilization threshold")
    return horizon, float(limit)


@dataclass(frozen=True, slots=True)
class Policy:
    """Assumptions supplied by the deployed method, never inferred from missing rows."""

    roles: tuple[str, ...]
    expected: frozenset[tuple[str, str]]
    required: tuple[str, ...]
    no_rework: bool
    window: tuple[int, int] | None
    capacity: int | None
    wait_limit: int | None
    utilization_limit: float
    horizon: int | None
    currency: str | None
    detail_depth: int

    @classmethod
    def parse(cls, parameters: Mapping[str, Parameter]) -> Self:
        """Reject inapplicable parameters before any comparison."""
        if parameters.keys() - {
            "optional",
            "detail_depth",
            "capacity",
            "window_start_ms",
            "window_end_ms",
            "wait_limit_ms",
            "utilization_limit",
            "horizon_ms",
            "currency",
            "required",
            "expected",
            "no_rework",
        }:
            raise ValueError("Unknown process parameter")
        detail_depth = integer(parameters.get("detail_depth", 0))
        if not 0 <= detail_depth <= 12:
            raise ValueError("Invalid process detail depth")
        extra = _items(parameters, "optional")
        if set(extra) - _EXTRA or (
            {"ready_ms", "object_ready_ms"}.intersection(extra)
            and "start_ms" not in extra
        ):
            raise ValueError("Invalid process roles")
        currency = parameters.get("currency")
        if ("cost_minor" in extra) != (currency is not None) or (
            currency is not None
            and not re.fullmatch("[A-Z]{3}", text(currency))
        ):
            raise ValueError("Costs require one currency")
        window, capacity = _capacity(parameters, extra)
        horizon, limit = _utilization(parameters, window, capacity)
        wait = (
            integer(parameters["wait_limit_ms"])
            if "wait_limit_ms" in parameters
            else None
        )
        if wait is not None and (wait < 0 or "ready_ms" not in extra):
            raise ValueError("Waiting requires readiness")
        no_rework = parameters.get("no_rework", False)
        if not isinstance(no_rework, bool):
            raise ValueError("Expected boolean rework rule")
        return cls(
            _CORE + extra,
            frozenset(map(_arc, _items(parameters, "expected"))),
            _items(parameters, "required"),
            no_rework,
            window,
            capacity,
            wait,
            limit,
            horizon,
            text(currency) if currency is not None else None,
            detail_depth,
        )
