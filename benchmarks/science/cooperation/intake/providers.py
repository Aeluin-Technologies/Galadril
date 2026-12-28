"""One common intake projection, with separate provider and adapter outcomes."""

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from time import perf_counter_ns
from warnings import catch_warnings, simplefilter

import numpy as np
from amarth.discovery.constraint import (
    Matrix,
    Method,
    Rows,
    StaticDesign,
    fit_static,
    read_endpoints,
)
from tests.static_panel.static_panel import METHODS, official


@dataclass(frozen=True)
class Call:
    """Preserve native marks even if the decoder cannot accept them."""

    status: str
    native: Matrix | None
    elapsed_ns: int
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class Pair:
    """Two attempts on the identical ordered binary64 tape."""

    units: int
    digest: str
    method: Method
    direct: Call
    wrapper: Call

    @property
    def consistent(self) -> bool:
        """Check wrapper admission separately from raw endpoint fidelity."""
        if self.direct.status != "ok":
            return False
        if self.units == 24:
            return self.wrapper.status == "refused:dimensions"
        return (
            self.wrapper.status == "ok"
            and self.wrapper.native == self.direct.native
        )


def _attempt(
    method: Method, invoke: Callable[[], Matrix], *, wrapper: bool
) -> Call:
    start = perf_counter_ns()
    native = None
    status = "ok"
    with catch_warnings(record=True) as events:
        simplefilter("always")
        try:
            native = invoke()
            read_endpoints(
                [list(row) for row in native], 4, circles=method == "fci"
            )
        except Exception as error:
            # One failed method must not erase the paired attempt.
            status = "failed:" + type(error).__name__
            if wrapper and type(error) is ValueError:
                if error.args == ("Unsupported dimensions",):
                    status = "refused:dimensions"
                elif error.args in (
                    ("Singular covariance",),
                    ("Unstable covariance",),
                    ("Nonfinite covariance",),
                ):
                    status = "abstained:covariance"
        warnings = tuple(event.category.__name__ for event in events)
    return Call(status, native, perf_counter_ns() - start, warnings)


def compare(rows: Rows) -> tuple[Pair, ...]:
    """Run each pinned method once per interface, with no identity or outcome input."""
    if len(rows) not in (24, 256) or any(len(row) != 4 for row in rows):
        raise ValueError("Unexpected intake dimensions")
    data = np.asarray(rows, dtype=np.float64)
    if not np.isfinite(data).all():
        raise ValueError("Nonfinite intake")
    digest = sha256(
        b"intake/PQMR/v1\0" + data.astype("<f8", copy=False).tobytes()
    ).hexdigest()
    outputs: list[Pair] = []
    for method in METHODS:
        design = StaticDesign(
            method=method,
            columns=("P", "Q", "M", "R"),
            independent_sampling_units=True,
            acyclic=True,
            faithful=True,
            linear_gaussian=True,
            selection_free=True,
            causal_sufficiency=True,
        )
        direct = _attempt(
            method, lambda m=method: official(m, data.copy()), wrapper=False
        )
        wrapper = _attempt(
            method, lambda d=design: fit_static(rows, d).matrix, wrapper=True
        )
        outputs.append(Pair(len(rows), digest, method, direct, wrapper))
    return tuple(outputs)
