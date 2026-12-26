"""Private grading primitives. None of these records cross a worker boundary."""

import hashlib
import math
import random
from dataclasses import dataclass
from enum import StrEnum


class Arm(StrEnum):
    """Fixed order before rotation."""

    BM25 = "bm25"
    DENSE = "dense"
    HYBRID = "hybrid"
    OFFICIAL = "official"
    WALK = "walk"
    SEEDS = "seeds"


class Outcome(StrEnum):
    """Measured terminal states. Missing prerequisites are outside this type."""

    OK = "ok"
    GRAPH = "graph"
    FALLBACK = "official_dense"
    FAILED = "failure"
    REFUSED = "refused"
    HIDDEN = "official_hidden_error"
    MISSING = "official_missing_seeds"
    TIMEOUT = "timeout"
    CAP = "budget"
    NO_INPUT = "no_eligible_sessions"


@dataclass(frozen=True, slots=True, repr=False)
class Score:
    """Five session-level diagnostics on one answerable history."""

    recall: float
    joint: float
    mrr: float
    ndcg: float
    context: float


def pilot() -> tuple[int, ...]:
    """Select eight positions independently of all content and labels."""
    return tuple(
        sorted(
            range(500),
            key=lambda i: hashlib.sha256(f"pilot-v1/{i}".encode()).digest(),
        )[:8]
    )


def schedule(position: int) -> tuple[Arm, ...]:
    """Balance execution order by position without filtering failed arms."""
    if not 0 <= position < 500:
        raise ValueError("Invalid cohort position")
    arms = tuple(Arm)
    block, offset = divmod(position, len(arms))
    row = arms[offset:] + arms[:offset]
    return row[::-1] if block % 2 else row


def selected(
    arm: Arm, outcome: Outcome, order: tuple[int, ...], parents: tuple[int, ...]
) -> tuple[int, ...]:
    """Check all ranks before reducing to the first child of each parent."""
    if not isinstance(arm, Arm) or not isinstance(outcome, Outcome):
        raise ValueError("Unknown terminal state")
    if outcome not in (Outcome.OK, Outcome.GRAPH, Outcome.FALLBACK):
        if order:
            raise ValueError("Failed result cannot contain hits")
        return ()
    if (arm == Arm.OFFICIAL) != (outcome in (Outcome.GRAPH, Outcome.FALLBACK)):
        raise ValueError("Missing or unexpected official classification")
    if (
        len(set(order)) != len(order)
        or any(type(i) is not int or not 0 <= i < len(parents) for i in order)
        or (
            arm in (Arm.DENSE, Arm.HYBRID, Arm.OFFICIAL)
            and len(order) != len(parents)
        )
    ):
        raise ValueError("Invalid candidate permutation")
    winners: dict[int, int] = {}
    for child in order:
        winners.setdefault(parents[child], child)
    return tuple(winners.values())[:5]


def grade(
    arm: Arm,
    outcome: Outcome,
    order: tuple[int, ...],
    parents: tuple[int, ...],
    gold: frozenset[int],
    covered: frozenset[int],
) -> Score:
    """Keep inaccessible or missing supports in the original denominator."""
    if not gold:
        raise ValueError("No reference for answerable case")
    winners = selected(arm, outcome, order, parents)
    ranks = [i for i, child in enumerate(winners, 1) if parents[child] in gold]
    ideal = math.fsum(1 / math.log2(i + 2) for i in range(min(len(gold), 5)))
    return Score(
        len(ranks) / len(gold),
        float(len(ranks) == len(gold)),
        1 / ranks[0] if ranks else 0.0,
        math.fsum(1 / math.log2(i + 1) for i in ranks) / ideal,
        sum(child in covered and parents[child] in gold for child in winners)
        / len(gold),
    )


def interval(paired: list[float]) -> tuple[float, float]:
    """Interpolate percentile limits for paired native-minus-dense differences."""
    n = len(paired)
    if n != 470 or any(not -1 <= v <= 1 for v in paired):
        raise ValueError("Incomplete primary contrast")
    rng = random.Random(255)
    draws = sorted(
        math.fsum(paired[rng.randrange(n)] for _ in range(n)) / n
        for _ in range(10_000)
    )

    def percentile(p: float) -> float:
        offset = p * (len(draws) - 1)
        low = math.floor(offset)
        return draws[low] + (offset - low) * (draws[low + 1] - draws[low])

    return percentile(0.025), percentile(0.975)
