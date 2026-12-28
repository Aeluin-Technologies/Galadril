"""Separate numerical fidelity, assignment accuracy and effect sensitivity."""

from dataclasses import dataclass
from math import fsum
from statistics import fmean

from science.registers.cohorts import Truth
from science.registers.estimation import Fit
from science.registers.grading import Trial, grade
from science.registers.sensitivity import Sensitivity
from science.registers.triad_reader import Evidence
from science.registers.triads import STATES


@dataclass(frozen=True, slots=True)
class Experiment:
    """One grading unit with its ordered conditional tables and point controls."""

    environment: int
    truth: tuple[Truth, ...]
    states: tuple[str, ...]
    points: dict[str, Fit]
    sensitivity: Sensitivity


def fidelity(rows: list[Evidence]) -> dict[str, object]:
    """Compare both estimators with exhaustive LI under the same fitted model."""
    report: dict[str, object] = {}
    tv: list[float] = []
    for row in rows:
        empirical = [row.draws.count(str(i)) / 128 for i in range(len(STATES))]
        tv.append(
            fsum(abs(p - q) for p, q in zip(empirical, row.exact, strict=True))
            / 2
        )
    report.update(joint_tv_mean=fmean(tv), joint_tv_max=max(tv))
    for label in ("frequency", "marginal"):
        errors = [
            tuple(
                abs(p - (r.exact[0] + r.exact[i + 1]))
                for i, p in enumerate(
                    r.frequencies() if label == "frequency" else r.marginal
                )
            )
            for r in rows
        ]
        by_edge = [[e[i] for e in errors] for i in range(3)]
        report[label + "_mean"] = [fmean(e) for e in by_edge]
        report[label + "_max"] = [max(e) for e in by_edge]
    return report


def support(panels: list[Sensitivity]) -> dict[str, int]:
    """Count every occurrence, even if a repeated table needed just one fit."""
    negative = positive = zero = missing = changes = 0
    for panel in panels:
        values = [panel.fits[i].amarth for i in panel.order]
        accepted = [v for v in values if v is not None]
        if len(values) != 128 or len(accepted) + panel.missing != 128:
            raise ValueError("Incomplete support accounting")
        negative += sum(v < 0 for v in accepted)
        positive += sum(v > 0 for v in accepted)
        zero += accepted.count(0.0)
        missing += panel.missing
        changes += int(bool(accepted) and min(accepted) < 0 < max(accepted))
    return {
        "occurrences": len(panels) * 128,
        "distinct_tables": sum(len(p.fits) for p in panels),
        "missing": missing,
        "positive": positive,
        "negative": negative,
        "zero": zero,
        "sign_changes": changes,
    }


def compare(
    profile: str,
    trials: list[Experiment],
    predictions: dict[str, tuple[float, ...]],
) -> dict[str, object]:
    """Apply the registered paired loss without selecting on support or on sign."""
    truth = tuple(subject.assigned for t in trials for subject in t.truth)
    report: dict[str, object] = {
        "profile": profile,
        "sensitivity": support([t.sensitivity for t in trials]),
        "brier": {
            name: fmean(
                (s - z) ** 2 for s, z in zip(scores, truth, strict=True)
            )
            for name, scores in predictions.items()
        },
    }
    for key, base, candidate in (
        ("primary", "matched", "sampled"),
        ("measurement", "direct", "matched"),
        ("logistic_control", "logistic", "matched"),
        ("conditional_control", "matched", "conditional"),
        ("exact_control", "matched", "exact"),
    ):
        matched = [
            Trial(t.environment, t.truth, t.points[base], t.points[candidate])
            for t in trials
        ]
        report[key] = {
            "first": base,
            "second": candidate,
            **grade(profile, matched),
        }
    return report
