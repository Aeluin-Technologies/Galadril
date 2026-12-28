"""Apply the registered scientific rules independently of numerical agreement."""

from typing import Literal

from science.amarth_calibration.scoring import Bounds, Rate, Summary

type Decision = Literal[
    "pass", "fail", "incomplete", "unavailable", "inconclusive", "descriptive"
]


def threshold(phase: str, value: float | None, ceiling: float) -> Decision:
    """Compare a complete-panel statistic to its preregistered upper bound."""
    if phase == "replay":
        return "descriptive"
    if value is None:
        return "incomplete"
    return "pass" if value <= ceiling else "fail"


def _wilson(rate: Rate, planned: int, band: Bounds) -> Decision:
    if rate.n == 0:
        return "unavailable"
    if rate.n != planned or rate.wilson95 is None or rate.rate is None:
        return "incomplete"
    lower, upper = rate.wilson95
    minimum, maximum = band
    if minimum <= lower <= upper <= maximum:
        return "pass"
    if minimum <= rate.rate <= maximum:
        return "inconclusive"
    return "fail"


def panel(phase: str, surface: str, summary: Summary) -> dict[str, Decision]:
    """Grade intervals on each surface and rejection only under the null."""
    coverage = (0.90, 0.98)
    n = summary.planned
    decisions: dict[str, Decision] = {
        "points": "pass" if summary.accepted == n else "incomplete",
        "p_values": "pass" if summary.rejection.n == n else "incomplete",
        "coverage": _wilson(summary.coverage, n, coverage),
        "coverage_at_minus_half": _wilson(
            summary.coverage_at_minus_half, n, coverage
        ),
        "coverage_at_plus_half": _wilson(
            summary.coverage_at_plus_half, n, coverage
        ),
    }
    if surface == "null":
        decisions["null_rejection"] = _wilson(
            summary.rejection, n, (0.03, 0.07)
        )
    if phase == "replay":
        return {key: "descriptive" for key in decisions}
    return decisions


def overall(criteria: dict[str, Decision]) -> Decision:
    """Missing coverage prevents a positive calibration verdict."""
    if not criteria:
        return "incomplete"
    states = set(criteria.values())
    priority: tuple[Decision, ...] = (
        "fail",
        "incomplete",
        "unavailable",
        "inconclusive",
        "descriptive",
    )
    for status in priority:
        if status in states:
            return status
    return "pass"
