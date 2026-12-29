"""Single-release simulation comparing equal-budget two-phase estimators."""

import json
import resource
from dataclasses import dataclass
from hashlib import sha256
from statistics import fmean, variance
from time import perf_counter_ns, process_time_ns

from pydantic import TypeAdapter
from science.allocation.generator import Trial, generate
from science.cooperation.audits.design import (
    Checks,
    Release,
    Vector,
    Verification,
    estimate,
    positions,
    residuals,
)
from science.cooperation.audits.freeze import (
    PILOT_SHA,
    Forecast,
    fixture,
    freeze,
)
from science.cooperation.projection import Projected
from science.evidence import publish
from science.metrics import paired
from science.registers.decisions import choice
from science.registers.estimation import fit

_KEY = b"public development tests only!!!"


@dataclass(frozen=True, slots=True)
class Result:
    """Retain refusals and measure completed and failed attempts."""

    status: str
    elapsed_ns: int
    value: float | None = None
    uncertainty: float | None = None
    direct: float | None = None
    adapter_ns: int = 0
    direct_ns: int = 0


def _correct(scores: Vector, outcomes: Vector, checks: Checks) -> Result:
    start = perf_counter_ns()
    try:
        if len(checks) != 6 or len(outcomes) != 24:
            raise ValueError("Invalid six-check budget")
        result = estimate(scores, outcomes, checks)
    except (ValueError, ArithmeticError):
        return Result("audit_error", perf_counter_ns() - start)
    return Result(
        "corrected", perf_counter_ns() - start, result.value, result.variance
    )


def _legacy(scores: Vector, outcomes: Vector) -> Result:
    start = perf_counter_ns()
    try:
        finding = fit(tuple(choice(p) for p in scores), outcomes)
    except (ValueError, ArithmeticError, RuntimeError, TypeError):
        return Result("provider_error", perf_counter_ns() - start)
    return Result(
        finding.status,
        perf_counter_ns() - start,
        finding.amarth,
        direct=finding.official,
        adapter_ns=finding.adapter_ns,
        direct_ns=finding.direct_ns,
    )


def _run(
    forecast: Forecast, outcomes: Vector, receipt: Release
) -> dict[str, Result]:
    if receipt.source != forecast.source:
        raise ValueError("Different confirmation roster")
    results = {
        name: _correct(scores, outcomes, receipt.checks)
        for name, scores in forecast.alternatives().items()
    }
    results["legacy_hgb"] = _legacy(forecast.hgb, outcomes)
    results["legacy_li"] = _legacy(forecast.exact, outcomes)
    return results


@dataclass(frozen=True, slots=True)
class Grade:
    """Grader-only diagnostics. Never return them to a forecaster."""

    fit: Result
    error: float | None
    loss: float
    brier: float | None = None
    design_variance: float | None = None


def _grade(result: Result, effect: float) -> Grade:
    if result.value is None:
        return Grade(result, None, 1.0)
    error = result.value - effect
    return Grade(result, error, min(1.0, error**2))


@dataclass(frozen=True, slots=True)
class Panel:
    """Full record of one shared environment and its private references."""

    release: Release
    profile: str
    effect: float
    screened: bool
    grades: dict[str, Grade]


def _evaluate(
    trial: Trial,
    forecast: Forecast,
    receipt: Release,
    results: dict[str, Result],
) -> Panel:
    truth = trial.truth
    outcomes = trial.visible.responses
    population = tuple(
        Verification(i, z) for i, z in enumerate(truth.assignments)
    )
    grades = {
        name: _grade(result, truth.effect) for name, result in results.items()
    }
    for name, scores in forecast.alternatives().items():
        brier = fmean(
            (p - z) ** 2 for p, z in zip(scores, truth.assignments, strict=True)
        )
        uncertainty = (
            (1 - 6 / 24) * variance(residuals(scores, outcomes, population)) / 6
        )
        row = grades[name]
        grades[name] = Grade(row.fit, row.error, row.loss, brier, uncertainty)
    reference = estimate((0.5,) * 24, outcomes, population)
    grades["verified"] = _grade(
        Result("grader", 0, reference.value), truth.effect
    )
    return Panel(
        receipt, truth.profile, truth.effect, forecast.agreements < 25, grades
    )


def _summary(rows: list[Grade]) -> dict[str, float | None]:
    errors = [row.error for row in rows if row.error is not None]
    briers = [row.brier for row in rows if row.brier is not None]
    estimates = [
        row.fit.uncertainty for row in rows if row.fit.uncertainty is not None
    ]
    actual = [
        row.design_variance for row in rows if row.design_variance is not None
    ]
    return {
        "loss": fmean(row.loss for row in rows),
        "bias": fmean(errors) if errors else None,
        "rmse": fmean(e**2 for e in errors) ** 0.5 if errors else None,
        "failures": len(rows) - len(errors),
        "brier": fmean(briers) if briers else None,
        "sample_variance": fmean(estimates) if estimates else None,
        "design_variance": fmean(actual) if actual else None,
        "elapsed_ns": sum(row.fit.elapsed_ns for row in rows),
    }


def _report(rows: tuple[Panel, ...]) -> dict[str, object]:
    def losses(name: str) -> dict[str, float]:
        return {row.release.source: row.grades[name].loss for row in rows}

    contrast = paired(losses("li"), losses("hgb"), seed=20261228, draws=10000)
    return {
        "hgb_minus_li": [contrast.mean, contrast.lower, contrast.upper],
        "screened": sum(r.screened for r in rows),
        "one_group": sum(
            len({v.assigned for v in r.release.checks}) == 1 for r in rows
        ),
        "arms": {
            name: _summary([r.grades[name] for r in rows])
            for name in rows[0].grades
        },
        "profiles": {
            profile: {
                name: _summary(
                    [r.grades[name] for r in rows if r.profile == profile]
                )
                for name in rows[0].grades
            }
            for profile in sorted({r.profile for r in rows})
        },
    }


def main() -> None:
    """Seal all blind forecasts, release six labels, run once, then grade."""
    start, cpu = perf_counter_ns(), process_time_ns()
    trials = tuple(generate(_KEY, "development", i) for i in range(100))
    forecasts = freeze(
        tuple(Projected.blind(t.visible) for t in trials), fixture()
    )
    encoded = TypeAdapter(tuple[Forecast, ...]).dump_json(forecasts)
    seal = sha256(encoded).hexdigest()
    publish("forecasts.json", encoded)
    publish("seal.sha256", seal.encode("ascii"))
    releases = tuple(
        Release(
            seal,
            f.source,
            i,
            tuple(
                Verification(j, t.truth.assignments[j]) for j in positions(i)
            ),
        )
        for i, (f, t) in enumerate(zip(forecasts, trials, strict=True))
    )
    publish(
        "confirmations.json",
        TypeAdapter(tuple[Release, ...]).dump_json(releases),
    )
    results = tuple(
        _run(f, t.visible.responses, r)
        for f, t, r in zip(forecasts, trials, releases, strict=True)
    )
    publish(
        "estimates.json",
        TypeAdapter(tuple[dict[str, Result], ...]).dump_json(results),
    )
    rows = tuple(
        _evaluate(t, f, r, values)
        for t, f, r, values in zip(
            trials, forecasts, releases, results, strict=True
        )
    )
    publish("grades.json", TypeAdapter(tuple[Panel, ...]).dump_json(rows))
    report = _report(rows)
    report.update(
        seal=seal,
        pilot=PILOT_SHA,
        elapsed_ns=perf_counter_ns() - start,
        cpu_ns=process_time_ns() - cpu,
        rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    )
    publish("summary.json", json.dumps(report, allow_nan=False).encode())
    del report["profiles"]
    print(json.dumps(report, allow_nan=False))
    if any(
        v.status.endswith("_error")
        for result in results
        for v in result.values()
    ):
        raise ValueError("Failed attempts retained in development replay")


if __name__ == "__main__":
    main()
