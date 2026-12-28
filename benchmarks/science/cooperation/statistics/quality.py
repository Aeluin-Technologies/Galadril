"""Custodian-only summaries of one arm after all environments are sealed."""

from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
from math import fsum, isfinite
from statistics import fmean

from science.metrics import forecast

_CUTS = tuple(k / 10 for k in range(1, 10))


@dataclass(frozen=True, slots=True, repr=False)
class Record:
    """One eligible environment with ordered booking truth and arm outputs.

    A missing or nonfinite estimate incurs unit loss, independently of
    whether the linker returned scores. A missing score vector describes
    a whole unscored roster. The caller checks roster identity and order.
    """

    effect: float
    assignments: tuple[int, ...]
    estimate: float | None
    scores: tuple[float, ...] | None
    status: str
    loss: float

    def __post_init__(self) -> None:
        if isinstance(self.effect, bool) or isinstance(self.estimate, bool):
            raise ValueError("Invalid binary indicator as an effect")
        if not self.status.strip() or not isfinite(self.effect):
            raise ValueError("Missing status or invalid structural effect")
        if not self.assignments or any(
            type(a) is not int or a not in (0, 1) for a in self.assignments
        ):
            raise ValueError("Missing or nonbinary allocation")
        if self.scores is not None and (
            len(self.scores) != len(self.assignments)
            or any(isinstance(p, bool) or not 0 <= p <= 1 for p in self.scores)
        ):
            raise ValueError("Expected complete aligned linkage scores")
        expected = 1.0
        if self.estimate is not None and isfinite(self.estimate):
            expected = min(1.0, abs(self.estimate - self.effect)) ** 2
        if isinstance(self.loss, bool) or self.loss != expected:
            raise ValueError("Allocation loss disagrees with structural target")


def _calibration(pairs: list[tuple[int, float]]) -> dict[str, object]:
    bins: list[list[tuple[int, float]]] = [[] for _ in range(10)]
    for assignment, score in pairs:
        bins[bisect_right(_CUTS, score)].append((assignment, score))
    table: list[dict[str, int | float | None]] = []
    gaps: list[float] = []
    for group in bins:
        predicted = fmean(p for _, p in group) if group else None
        observed = fmean(a for a, _ in group) if group else None
        if predicted is not None and observed is not None:
            gaps.append(len(group) * abs(predicted - observed))
        table.append(
            {
                "count": len(group),
                "mean_score": predicted,
                "observed_rate": observed,
            }
        )
    return {
        "calibration": table,
        "ece": fsum(gaps) / len(pairs) if pairs else None,
        "brier": fmean((p - a) ** 2 for a, p in pairs) if pairs else None,
    }


def _linkage(records: list[Record]) -> dict[str, object]:
    bookings = sum(len(row.assignments) for row in records)
    actual = sum(sum(row.assignments) for row in records)
    pairs = [
        pair
        for row in records
        if row.scores is not None
        for pair in zip(row.assignments, row.scores, strict=True)
    ]
    linked = sum(p > 0.5 for _, p in pairs)
    correct = sum(a for a, p in pairs if p > 0.5)
    false_links = linked - correct
    ties = sum(p == 0.5 for _, p in pairs)
    decided_negatives = sum(a == 0 and p != 0.5 for a, p in pairs)
    return {
        "bookings": bookings,
        "true_links": actual,
        "true_nonlinks": bookings - actual,
        "scored": len(pairs),
        "missing_scores": bookings - len(pairs),
        "ties": ties,
        "decided_links": linked,
        "decided_nonlinks": len(pairs) - linked - ties,
        "true_positives": correct,
        "false_links": false_links,
        "missed_links": sum(a for a, p in pairs if p < 0.5),
        "false_link_rate": false_links / (bookings - actual)
        if bookings > actual
        else None,
        "decided_true_nonlinks": decided_negatives,
        "conditional_false_link_rate": false_links / decided_negatives
        if decided_negatives
        else None,
        "precision": correct / linked if linked else None,
        "recall": correct / actual if actual else None,
        **_calibration(pairs),
    }


def report(records: list[Record]) -> dict[str, object]:
    """Summarize every environment, retaining failures in the primary loss.

    Conditional effect errors use finite estimates only. Calibration pools
    all scored bookings, including unresolved ties, in left-closed deciles
    with one included in the last bin. The absolute bin gap is weighted by
    scored count. A score measures a proposed link, without any guarantee
    that the fitted frequency is a posterior probability.

    The false link rate uses all true nonlinks. The conditional rate uses
    true nonlinks with a decision. A missed link is an explicit negative
    decision for a true link. Recall counts ties and omissions as misses.

    Raises:
        ValueError: No eligible environments or nonfinite effect errors.
    """
    if not records:
        raise ValueError("No eligible environments")
    answers = [
        (r.effect, r.estimate)
        for r in records
        if r.estimate is not None and isfinite(r.estimate)
    ]
    truth = [v for v, _ in answers]
    estimates = [v for _, v in answers]
    return {
        "environments": len(records),
        "statuses": dict(sorted(Counter(r.status for r in records).items())),
        "accepted": len(answers),
        "conditional_rmse": forecast(truth, estimates).rmse
        if answers
        else None,
        "conditional_bias": fmean(e - t for t, e in answers)
        if answers
        else None,
        "all_loss": fmean(r.loss for r in records),
        **_linkage(records),
    }
