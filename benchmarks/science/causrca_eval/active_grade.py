"""Private exact integration of one simulated inspection per paid policy."""

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction

from science.causrca_eval.active import COST, Distribution, Table

type Sample = tuple[Table, tuple[str, ...]]
type Counts = defaultdict[str, Fraction]
POLICIES = ("prior", "challenge", "uniform", "active")


@dataclass(frozen=True)
class Bin:
    """Expected count and unnormalized sums for a top-class reliability bin."""

    mass: float
    confidence_mass: float
    correct_mass: float


@dataclass(frozen=True)
class Metrics:
    """Counts are expected totals. Loss, acquisition cost and ECE are means."""

    runs: int
    supported: int
    empty: int
    broad: int
    bins: tuple[Bin, ...]
    checks: float
    cost: float
    brier: float
    net_loss: float
    coverage: float
    correct: float
    wrong: float
    abstained: float
    ece: float
    active_comparison: dict[str, float]


def _posterior(
    table: Table, channel: str | None, truth: tuple[str, ...], flipped: bool
) -> Distribution:
    if channel is None:
        return table.prior
    return table.branches[channel][int((channel in truth) != flipped)]


def _record(
    tally: Counts, p: Distribution, target: int, paid: bool, mass: Fraction
) -> tuple[int | None, Fraction]:
    """Record one possible reading, counting OTHER in calibration only as a class."""
    best = max(range(len(p)), key=p.__getitem__)
    declared = best if best < len(p) - 1 and p[best] > Fraction(1, 2) else None
    status = (
        "abstained"
        if declared is None
        else "correct"
        if declared == target
        else "wrong"
    )
    loss = Fraction(1) - 2 * p[target] + sum((q * q for q in p), Fraction())
    bucket = min(9, int(10 * p[best]))
    tally[status] += mass
    tally["checks"] += mass * paid
    tally["loss"] += mass * loss
    tally[f"mass{bucket}"] += mass
    tally[f"confidence{bucket}"] += mass * p[best]
    tally[f"correct{bucket}"] += mass * int(best == target)
    tally[f"gap{bucket}"] += mass * (p[best] - int(best == target))
    return declared, mass * (loss + COST * paid)


def summarize(rows: list[Sample], accuracy: Fraction) -> dict[str, Metrics]:
    """Average risks, never forecasts, over uniform draws and correct/flip events."""
    if not rows or not 0 <= accuracy <= 1:
        raise ValueError("Invalid inspection cohort")
    totals: dict[str, Counts] = {
        name: defaultdict(Fraction) for name in POLICIES
    }
    supported = 0
    for table, actual in rows:
        truth = tuple(sorted(actual))
        if not truth or len(set(truth)) != len(truth):
            raise ValueError("Invalid manipulated set")
        target = (
            table.rivals.index(truth)
            if truth in table.rivals
            else len(table.rivals)
        )
        supported += int(target < len(table.rivals))
        choices: tuple[str | None, ...] = tuple(table.branches) or (None,)
        risks = dict.fromkeys(POLICIES, Fraction())
        for draw in choices:
            for flipped, probability in (
                (False, accuracy),
                (True, 1 - accuracy),
            ):
                mass = probability / len(choices)
                verdicts: dict[str, int | None] = {}
                questions = (None, table.challenge, draw, table.active)
                for name, question in zip(POLICIES, questions, strict=True):
                    posterior = _posterior(table, question, truth, flipped)
                    verdict, loss = _record(
                        totals[name],
                        posterior,
                        target,
                        question is not None,
                        mass,
                    )
                    risks[name] += loss
                    verdicts[name] = verdict
                active = verdicts["active"]
                for name, question in zip(POLICIES, questions, strict=True):
                    old = verdicts[name]
                    tally = totals[name]
                    if question != table.active:
                        tally["different_question"] += mass
                    if old != active:
                        tally["disagree"] += mass
                        if active is not None:
                            if active == target:
                                tally["new_correct"] += mass
                            elif old is None or old == target:
                                tally["new_wrong"] += mass
                            else:
                                tally["wrong_to_other_wrong"] += mass
                            if old is not None and active == target:
                                tally["corrected"] += mass
                            if old == target:
                                tally["regressed"] += mass
        for name, risk in risks.items():
            delta = risk - risks["active"]
            totals[name][
                "better" if delta > 0 else "worse" if delta < 0 else "tied"
            ] += Fraction(1)
    n = len(rows)
    fields = (
        "different_question",
        "disagree",
        "new_correct",
        "new_wrong",
        "wrong_to_other_wrong",
        "corrected",
        "regressed",
        "better",
        "worse",
        "tied",
    )
    return {
        name: Metrics(
            n,
            supported,
            sum(not tab.rivals for tab, _ in rows),
            sum(len(tab.rivals) >= 3 for tab, _ in rows),
            tuple(
                Bin(
                    float(t[f"mass{i}"]),
                    float(t[f"confidence{i}"]),
                    float(t[f"correct{i}"]),
                )
                for i in range(10)
            ),
            float(t["checks"]),
            float(COST * t["checks"] / n),
            float(t["loss"] / n),
            float((t["loss"] + COST * t["checks"]) / n),
            float(1 - t["abstained"] / n),
            float(t["correct"]),
            float(t["wrong"]),
            float(t["abstained"]),
            float(sum(abs(t[f"gap{i}"]) for i in range(10)) / n),
            {k: float(t[k]) for k in fields},
        )
        for name, t in totals.items()
    }
