"""Remote, outcome-only fitting action for the fixed paired experiment."""

import json
import os
import resource
import signal
import sys
from array import array
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from math import isfinite
from pathlib import Path
from time import perf_counter_ns, process_time_ns
from typing import TYPE_CHECKING, TypedDict

from science.evidence import publish

if TYPE_CHECKING:
    from paired_effect import Estimate

_BASE = (
    "first",
    "limited",
    "history",
    "challenge",
    "critical",
    "current",
    "draws",
    "conditional",
    "exact",
    "calibrated",
    "adaptive",
    "without_li",
    "without_history",
)
_ARMS = (*_BASE, "hard", "semi", "joint")
_COUNT = 1000
_PAIRS = 12
_UID = 16
_STRIDE = _UID + 8 * _PAIRS * (1 + len(_BASE))
_LENGTH = 66 + 2 * _COUNT * _STRIDE
_CPU_NS = 600 * 10**9
_SECONDS = 1800
_MEMORY = 8 * 1024**3
type Vector = tuple[float, ...]
type Solver = Callable[[Vector, Vector, float], Estimate]


@dataclass(frozen=True, slots=True)
class Panel:
    """One opaque unit of evaluation with twelve ordered pair differences."""

    uid: str
    differences: Vector
    probabilities: tuple[Vector, ...]


class Measurement(TypedDict):
    """Report one posterior summary and the independently charged call."""

    mean: float
    lower: float
    upper: float
    positive: float
    cpu_ns: int
    elapsed_ns: int


def _panel(record: bytes) -> Panel:
    numbers = array("d")
    if numbers.itemsize != 8:
        raise RuntimeError("The paired wire format requires binary64")
    numbers.frombytes(record[_UID:])
    if sys.byteorder == "little":
        numbers.byteswap()
    if not all(isfinite(x) for x in numbers) or not all(
        0 <= p <= 1 for p in numbers[_PAIRS:]
    ):
        raise ValueError("Invalid paired observation or probability")
    vectors = tuple(
        tuple(numbers[i : i + _PAIRS]) for i in range(0, len(numbers), _PAIRS)
    )
    return Panel(record[:_UID].hex(), vectors[0], vectors[1:])


def decode(wire: bytes) -> tuple[str, tuple[Panel, ...]]:
    """Check framing and the entire batch before estimating any policy.

    The embedded digest checks integrity. The external grader binds that
    digest to the selected release independently.

    Raises:
        ValueError: Invalid framing, digest, roster or numeric fields.
    """
    if len(wire) != _LENGTH or wire[64] != 10 or wire[-1] != 10:
        raise ValueError("Incorrect paired input length or delimiters")
    payload = wire[65:-1]
    raw = bytes.fromhex(payload.decode("ascii"))
    digest = sha256(raw).hexdigest()
    if (
        raw.hex().encode("ascii") != payload
        or digest.encode("ascii") != wire[:64]
    ):
        raise ValueError("Noncanonical paired input or inconsistent digest")
    panels = tuple(
        _panel(raw[i : i + _STRIDE]) for i in range(0, len(raw), _STRIDE)
    )
    if len({panel.uid for panel in panels}) != _COUNT:
        raise ValueError("Duplicate paired input identifier")
    return digest, panels


def _invoke(panel: Panel, arm: str, solver: Solver) -> Measurement:
    start = perf_counter_ns()
    cpu = process_time_ns()
    selector = arm if arm in _BASE else "adaptive"
    q = panel.probabilities[_BASE.index(selector)]
    if arm == "hard":
        q = tuple(float(p > 0.5) for p in q)
    eta = 0.5 if arm == "semi" else 1.0 if arm == "joint" else 0.0
    result = solver(q, panel.differences, eta)
    charge = process_time_ns() - cpu
    elapsed = perf_counter_ns() - start
    if not all(
        isfinite(x) for x in (result.mean, result.lower, result.upper)
    ) or not (result.lower < result.upper and 0 <= result.positive <= 1):
        raise ValueError("Invalid paired fit summary")
    return Measurement(
        mean=result.mean,
        lower=result.lower,
        upper=result.upper,
        positive=result.positive,
        cpu_ns=charge,
        elapsed_ns=elapsed,
    )


def fit_row(
    panel: Panel,
    index: int,
    totals: dict[str, int],
    deadline: int,
    solver: Solver,
) -> dict[str, Measurement]:
    """Rotate execution while preserving registered output order.

    Each policy assumes independent orientations given the supplied
    marginals. Uncertainty in shared weights is outside this working law.

    Raises:
        TimeoutError: A policy CPU budget or the action deadline expired.
        ValueError: Invalid fit summary or model inputs.
        ArithmeticError: The estimator could not certify a numerical result.
    """
    offset = index % len(_ARMS)
    estimates: dict[str, Measurement] = {}
    for arm in _ARMS[offset:] + _ARMS[:offset]:
        used = totals.get(arm, 0)
        if used >= _CPU_NS or perf_counter_ns() >= deadline:
            raise TimeoutError("Paired fit budget exhausted before invocation")
        row = _invoke(panel, arm, solver)
        totals[arm] = used + row["cpu_ns"]
        if totals[arm] > _CPU_NS or perf_counter_ns() > deadline:
            raise TimeoutError("Paired fit exceeded its budget")
        estimates[arm] = row
    return {arm: estimates[arm] for arm in _ARMS}


def _line(value: object) -> str:
    return json.dumps(value, allow_nan=False, separators=(",", ":")) + "\n"


def main() -> None:
    """Run one private Linux fit and emit results only after all fits succeed.

    Raises:
        OSError: Resource limits or file operations failed.
        ValueError: Invalid release, threading configuration or summary.
        TimeoutError: Budget exhausted. The wall alarm also stops a stuck call.
    """
    start = perf_counter_ns()
    cpu = process_time_ns()
    deadline = start + _SECONDS * 10**9
    _ = signal.alarm(_SECONDS)
    resource.setrlimit(resource.RLIMIT_AS, (_MEMORY, _MEMORY))
    if any(
        os.environ.get(key) != "1"
        for key in (
            "OPENBLAS_NUM_THREADS",
            "OMP_NUM_THREADS",
            "MKL_NUM_THREADS",
        )
    ):
        raise ValueError("Single-thread linear algebra required")
    from paired_effect import estimate

    with Path("benchmarks/science/cooperation/adapt_fit.input").open(
        "rb"
    ) as stream:
        digest, panels = decode(stream.read(_LENGTH + 1))
    totals: dict[str, int] = {}
    lines: list[str] = []
    for i, panel in enumerate(panels):
        arms = fit_row(panel, i, totals, deadline, estimate)
        lines.append(_line({"uid": panel.uid, "arms": arms}))
    publish("results.jsonl", "".join(lines).encode("ascii"))
    costs = {
        "sha256": digest,
        "rows": len(lines),
        "calls": len(lines) * len(_ARMS),
        "policy_cpu_ns": {arm: totals[arm] for arm in _ARMS},
        "rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024,
        "cpu_ns": process_time_ns() - cpu,
        "elapsed_ns": perf_counter_ns() - start,
    }
    publish("costs.json", _line(costs).encode("ascii"))
    if perf_counter_ns() > deadline:
        raise TimeoutError("Paired output exceeded wall budget")
    _ = signal.alarm(0)


if __name__ == "__main__":
    main()
