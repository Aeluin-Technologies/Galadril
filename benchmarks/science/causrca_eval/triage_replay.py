"""Private paired grading of a sealed selective graph review."""

import json
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns, process_time_ns

from amarth.knowledge.triage import review_shares

from science.causrca import recordings
from science.causrca_eval import truth
from science.causrca_eval.runner import SYSTEMS
from science.causrca_eval.triage_plan import (
    PARTITIONS,
    PROVIDERS,
    Fit,
    read,
    roster,
    schedule,
    seal,
)
from science.causrca_eval.triage_score import Cell, Ranking, Shares, merit
from science.causrca_eval.triage_train import Case, inputs, training
from science.evidence import publish


@dataclass(frozen=True)
class Outcome:
    """One pair of potential rankings and its training-only estimate."""

    actual: Ranking
    initial: Ranking
    advised: Ranking
    forecast: Cell | None

    @property
    def gain(self) -> Fraction:
        """Return realized AP improvement for grading and the hindsight bound."""
        return merit(self.actual, self.advised) - merit(
            self.actual, self.initial
        )


type Summary = dict[str, str | None]


def report(rows: tuple[Outcome, ...], shares: Shares) -> Summary:
    """Integrate additive metrics exactly, keeping unsupported cases visible.

    Counts of corrections and regressions concern two named top leads.
    The calibration sample is the reviewed mass with a supported forecast.
    """
    wins = losses = known = observed = predicted = brier = Fraction()
    ap = hit = joint = covered = Fraction()
    for row, q in zip(rows, shares, strict=True):
        if not 0 <= q <= 1:
            raise ValueError("Invalid inclusion probability")
        for ranking, weight in ((row.initial, 1 - q), (row.advised, q)):
            ap += weight * merit(row.actual, ranking)
            hit += weight * bool(set(ranking[:1]).intersection(row.actual))
            joint += weight * set(row.actual).issubset(ranking[:3])
            covered += weight * bool(ranking)
        if row.initial and row.advised:
            old = row.initial[0] in row.actual
            new = row.advised[0] in row.actual
            wins += q * (new and not old)
            losses += q * (old and not new)
        if row.forecast is not None:
            event = int(row.gain > 0)
            rate = row.forecast.rate
            known += q
            observed += q * event
            predicted += q * rate
            brier += q * (event - rate) ** 2
    n = len(rows)
    return dict(
        n=str(n),
        calls=str(sum(shares, Fraction())),
        map3=str(ap / n),
        top1=str(hit / n),
        all3=str(joint / n),
        coverage=str(covered / n),
        corrected=str(wins),
        regressed=str(losses),
        calibrated=str(known),
        brier=str(brier / known) if known else None,
        predicted=str(predicted / known) if known else None,
        observed=str(observed / known) if known else None,
    )


def _grade(
    cases: tuple[Case, ...],
    labels: tuple[Ranking, ...],
    fit: Fit,
    provider: str,
) -> dict[str, object]:
    current = tuple(c.current for c in cases)
    strata = tuple(c.stratum for c in current)
    rows = tuple(
        Outcome(
            actual,
            c.current.ranking,
            c.graph if provider == "G" else c.official,
            fit.forecast(provider, c.current.stratum),
        )
        for c, actual in zip(cases, labels, strict=True)
    )
    out: dict[str, object] = {}
    actual_gains = tuple(
        row.gain if case.stratum else None
        for row, case in zip(rows, current, strict=True)
    )
    out["counts"] = [sum(c.stratum == k for c in current) for k in range(3)]
    for k in range(15):
        plans = schedule(strata, fit, provider, k)
        plans["oracle"] = review_shares(actual_gains, k)
        out[str(k)] = {
            key: report(rows, shares) for key, shares in plans.items()
        }
    for group in ("all", *SYSTEMS, "absent", "single", "multiple"):
        ids = tuple(
            i
            for i, c in enumerate(cases)
            if group
            in (
                "all",
                c.key.system,
                ("absent", "single", "multiple")[c.current.stratum],
            )
        )
        if not ids:
            continue
        arms = schedule(strata, fit, provider, 7)
        arms["initial"] = (Fraction(),) * len(cases)
        arms["full"] = (Fraction(1),) * len(cases)
        out[group] = {
            key: report(tuple(rows[i] for i in ids), tuple(q[i] for i in ids))
            for key, q in arms.items()
        }
    return out


def _check_groups(source: Path) -> None:
    groups: dict[tuple[str, str], str] = {}
    for row in recordings(source):
        if (
            row.system in SYSTEMS
            and groups.setdefault((row.system, row.scenario), row.split)
            != row.split
        ):
            raise ValueError("Cross-partition scenario")


@dataclass(frozen=True)
class Panel:
    """Grader-only evaluation inputs. Never release to the planner."""

    cases: tuple[Case, ...]
    labels: tuple[Ranking, ...]
    model: Fit


def replay(
    costs: dict[str, list[int]], *, expected_plan: str | None = None
) -> tuple[bytes, dict[str, Panel]]:
    """Check all inputs and optionally pin an earlier plan before evaluation truth."""
    root = Path("benchmarks/science")
    pilot = root / "pilot/replay"
    source = (pilot / "machine.zip").resolve(strict=True)
    evidence = root / "causrca_eval"
    _check_groups(source)
    raw = read(evidence / "triage_fit.json")
    if training(pilot) != raw:
        raise ValueError("Training release mismatch")
    model = Fit.model_validate_json(raw)
    plans = read(evidence / "triage_actions.txt")
    if expected_plan is not None and sha256(plans).hexdigest() != expected_plan:
        raise ValueError("Unexpected sealed actions")
    partitions = {
        PARTITIONS[s]: tuple(
            row for b in range(s, 9, 3) for row in inputs(pilot, b, costs)
        )
        for s in (1, 2)
    }
    if any(len(part) != 14 for part in partitions.values()):
        raise ValueError("Incomplete evaluation")
    pooled = "".join(
        roster(tuple(row.current for row in cases)) + "\n"
        for cases in partitions.values()
    ).encode("ascii")
    if seal(pooled, raw) != plans:
        raise ValueError("Advice plan mismatch")
    result: dict[str, object] = dict(
        training_json=raw.decode("ascii"),
        plans_sha256=sha256(plans).hexdigest(),
    )
    panels: dict[str, Panel] = {}
    for name, cases in partitions.items():
        labels = tuple(truth(source, row.key.selection) for row in cases)
        panels[name] = Panel(cases, labels, model)
        result[name] = {p: _grade(cases, labels, model, p) for p in PROVIDERS}
    if len(costs["flat"]) != len(costs["journal"]):
        raise ValueError("Mismatched graph access counts")
    return json.dumps(
        result, sort_keys=True, separators=(",", ":")
    ).encode(), panels


def main() -> None:
    """Publish the complete sealed score and a separate timing artifact."""
    start, cpu = perf_counter_ns(), process_time_ns()
    costs: dict[str, list[int]] = {"flat": [], "journal": []}
    result, _ = replay(costs)
    times = {
        key: dict(
            n=len(values),
            total=sum(values),
            median_twice=(
                sorted(values)[(len(values) - 1) // 2]
                + sorted(values)[len(values) // 2]
            )
            if values
            else None,
            p95=sorted(values)[(95 * len(values) - 1) // 100]
            if values
            else None,
            maximum=max(values) if values else None,
        )
        for key, values in costs.items()
    }
    publish("triage.json", result)
    publish(
        "timing.json",
        json.dumps(
            dict(
                arms=times,
                wall_ns=perf_counter_ns() - start,
                cpu_ns=process_time_ns() - cpu,
            ),
            sort_keys=True,
        ).encode(),
    )


if __name__ == "__main__":
    main()
