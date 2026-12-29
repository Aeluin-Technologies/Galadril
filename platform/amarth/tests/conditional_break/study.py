"""Fixed prospective synthetic comparison. See the signed PROTOCOL.md."""

import json
import resource
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass
from hashlib import sha256
from math import isclose, log, sqrt
from statistics import NormalDist, fmean
from time import perf_counter_ns, process_time_ns
from warnings import catch_warnings, simplefilter

import numpy as np
from amarth.discovery.breaks import BreakDesign, screen_break
from amarth.discovery.conditional import conditional_break
from amarth.discovery.temporal import Sample
from science.evidence import create

_DESIGN = BreakDesign(
    columns=("x", "y"),
    step=1,
    gaussian_var_one=True,
    exogenous_timing=True,
    fixed_horizon=True,
)
_COUNTS = (1000, 1000, 1000, 200, 200)


@dataclass(frozen=True)
class Tape:
    """Measurements and sealed simulator metadata, never passed jointly to a screen."""

    sample: Sample
    date: int
    seed: int
    digest: str


def _series(family: int, index: int) -> Tape:
    def rng(stream: int) -> np.random.Generator:
        return np.random.default_rng(
            np.random.SeedSequence((20261229, 901, family, index, stream))
        )

    date = int(rng(0).integers(64, 321))
    noise = rng(1).normal(size=(448, 2))
    seed = int(rng(2).integers(0, 1 << 63, dtype=np.uint64))
    x = y = latent = proxy_y = 0.0
    a = 0.15 if family == 1 else 0.0
    initial = (0.0, 0.2, 0.2, 1.5, 0.0)[family]
    points: list[tuple[int, float, float]] = []
    for t in range(-64, 384):
        b = -initial if family in (2, 3) and t >= date else initial
        scale = 2.0 if family == 4 and t >= date else 1.0
        u, v = noise.item(t + 64, 0), noise.item(t + 64, 1)
        next_y = 0.5 * y + b * x + 0.4 * u + scale * v
        if family == 2:
            proxy_y = 0.5 * proxy_y + b * latent + 0.4 * u + v
            intervened = 0.5 * y + b * (x + 1) + 0.4 * u + v
            # Intervening on the measured copy leaves the driver unchanged.
            if (
                x != latent
                or next_y != proxy_y
                or not isclose(intervened - proxy_y, b, abs_tol=1e-12)
            ):
                raise ValueError("Counterexample disagreement")
            latent = 0.6 * latent + u
        x, y = 0.6 * x + a * y + u, next_y
        if t >= 0:
            points.append((t, x, y))
    digest = sha256(np.asarray(points, dtype="<f8").tobytes()).hexdigest()
    return Tape(tuple(points), date, seed, digest)


@dataclass(frozen=True)
class Decision:
    """One alarm and its native diagnostic, including non-alarm peak locations."""

    alert: bool
    peak: int
    score: float
    probability: float | None


@dataclass(frozen=True)
class Attempt:
    """Failures and refusals stay in the denominator."""

    decision: Decision | None
    status: str
    elapsed_ns: int
    cpu_ns: int
    warnings: tuple[str, ...]

    @property
    def alarm(self) -> bool:
        """Charge missing attempts as no alarm."""
        return self.decision is not None and self.decision.alert


def _attempt(call: Callable[[], Decision]) -> Attempt:
    wall, cpu = perf_counter_ns(), process_time_ns()
    decision = None
    status = "ok"
    with catch_warnings(record=True) as caught:
        simplefilter("always")
        try:
            decision = call()
        except ValueError as error:
            status = f"refused:{error}"
        except Exception as error:
            status = f"failed:{type(error).__name__}"
        warnings = tuple(str(w.message) for w in caught)
    return Attempt(
        decision,
        status,
        perf_counter_ns() - wall,
        process_time_ns() - cpu,
        warnings,
    )


def _baseline(sample: Sample) -> Decision:
    result = screen_break(_DESIGN, sample)
    return Decision(
        result.reject_constant, result.peak_time, result.log_e, None
    )


def _candidate(sample: Sample, seed: int) -> Decision:
    result = conditional_break(_DESIGN, sample, seed=seed)
    return Decision(
        result.reject_constant,
        result.peak_time,
        result.statistic,
        result.probability,
    )


@dataclass(frozen=True)
class Record:
    """Complete paired replay with date only for the grader."""

    family: int
    index: int
    digest: str
    date: int | None
    seed: int
    existing: Attempt
    candidate: Attempt


def _pair(family: int, index: int) -> Record:
    tape = _series(family, index)
    original = _attempt(lambda: _baseline(tape.sample))
    candidate = _attempt(lambda: _candidate(tape.sample, tape.seed))
    return Record(
        family,
        index,
        tape.digest,
        tape.date if family >= 2 else None,
        tape.seed,
        original,
        candidate,
    )


def _wilson(hits: int, n: int) -> tuple[float, float]:
    quantile = NormalDist().inv_cdf(0.975)
    centre = hits + quantile**2 / 2
    radius = quantile * sqrt(hits * (1 - hits / n) + quantile**2 / 4)
    return (centre - radius) / (n + quantile**2), (centre + radius) / (
        n + quantile**2
    )


def _report(family: str, rows: list[Record], *, candidate: bool) -> bool:
    calls = [r.candidate if candidate else r.existing for r in rows]
    hits = sum(c.alarm for c in calls)
    n = len(rows)
    errors = [
        abs(c.decision.peak - row.date)
        for c, row in zip(calls, rows, strict=True)
        if c.decision and c.decision.alert and row.date is not None
    ]
    status = Counter(c.status for c in calls)
    print(
        "conditional",
        family,
        "candidate" if candidate else "existing",
        n,
        hits,
        _wilson(hits, n),
        fmean(errors) if errors else None,
        dict(status),
        sum(c.elapsed_ns for c in calls),
        sum(c.cpu_ns for c in calls),
        flush=True,
    )
    complete = status["ok"] >= 0.99 * n and not any(
        s.startswith("failed:") for s in status
    )
    if candidate and family == "pooled-null":
        return complete and 0.03 <= hits / n <= 0.07 and hits <= 100
    if candidate and family == "3":
        return complete and hits >= 0.9 * n and fmean(errors) <= 5
    return complete


def main() -> None:
    """Archive the fixed study once and report scientific failures separately."""
    start = perf_counter_ns()
    panels: list[list[Record]] = []
    with create("conditional.jsonl") as stream:
        for family, count in enumerate(_COUNTS):
            rows: list[Record] = []
            for index in range(count):
                row = _pair(family, index)
                stream.write(
                    (json.dumps(asdict(row), allow_nan=False) + "\n").encode()
                )
                rows.append(row)
            panels.append(rows)
    verdicts: list[bool] = []
    for group, records in [
        ("pooled-null", panels[0] + panels[1]),
        *((str(i), r) for i, r in enumerate(panels)),
    ]:
        for candidate in (False, True):
            verdicts.append(_report(group, records, candidate=candidate))
    weak = panels[2]
    delta = fmean(int(r.candidate.alarm) - int(r.existing.alarm) for r in weak)
    lower = delta - sqrt(2 * log(20) / len(weak))
    elapsed = (perf_counter_ns() - start) / 1e9
    print(
        "weak paired (existing, candidate)",
        dict(Counter((r.existing.alarm, r.candidate.alarm) for r in weak)),
        delta,
        lower,
    )
    print(
        "study elapsed s, Linux peak KiB",
        elapsed,
        resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    )
    print(
        "scientific criteria met",
        all(verdicts) and lower > 0.10 and elapsed < 480,
    )
    if any(
        c.status.startswith("failed:")
        for rows in panels
        for r in rows
        for c in (r.candidate, r.existing)
    ):
        raise ValueError("Incomplete panel")


if __name__ == "__main__":
    main()
