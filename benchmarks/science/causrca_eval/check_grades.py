"""Private, retrospective scoring of an ideal one-channel inspection."""

from dataclasses import dataclass
from statistics import fmean

from science.causrca_eval.checks import CheckPlan


@dataclass(frozen=True, slots=True)
class Assessment:
    """Residual ambiguity and coverage under a simulated perfect answer."""

    inspection: str | None
    worst_remaining: int
    exact: bool
    channel_recall: float
    false_rivals: int


def assess(
    plan: CheckPlan, actual: tuple[str, ...], inspection: str | None
) -> Assessment:
    """Retain missing and incomplete explanations after the oracle response."""
    causes = frozenset(actual)
    if not causes or len(causes) != len(actual):
        raise ValueError("invalid manipulated set")
    retained = [
        rival
        for rival in plan.rivals
        if (inspection in rival) == (inspection in causes)
    ]
    exact = tuple(sorted(causes)) in retained
    represented = {node for rival in retained for node in rival}
    return Assessment(
        inspection,
        plan.worst_remaining(inspection),
        exact,
        len(causes.intersection(represented)) / len(causes),
        len(retained) - int(exact),
    )


def summarize(assessments: list[Assessment]) -> dict[str, int | float]:
    """Report counts over all cases, keeping unsupported graph cases visible."""
    return {
        "runs": len(assessments),
        "inspections": sum(a.inspection is not None for a in assessments),
        "exact": sum(a.exact for a in assessments),
        "unique_correct": sum(
            a.exact and not a.false_rivals for a in assessments
        ),
        "unique_wrong": sum(
            not a.exact and a.false_rivals == 1 for a in assessments
        ),
        "mean_channel_recall": fmean(a.channel_recall for a in assessments),
        "empty": sum(not a.exact and not a.false_rivals for a in assessments),
        "worst_remaining_sum": sum(a.worst_remaining for a in assessments),
        "false_rivals_sum": sum(a.false_rivals for a in assessments),
    }
