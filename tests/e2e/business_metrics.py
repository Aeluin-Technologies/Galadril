"""Pure scoring for a separate evaluator. The retrieval process has no qrels dependency."""

import math
from dataclasses import dataclass


def recall_at(ranked: list[str], relevant: set[str], k: int) -> float:
    if not relevant or k < 1:
        raise ValueError("Recall requires nonempty qrels and a positive cutoff")
    return len(set(ranked[:k]) & relevant) / len(relevant)


@dataclass(frozen=True)
class Scores:
    """Binary relevance over all eligible unique messages, including missed positives."""

    recall: float
    precision: float
    f1: float
    average_precision: float
    ndcg50: float
    critical_recall: float | None
    passed: bool
    target: bool


def score(
    ranking: tuple[str, ...], relevant: set[str], critical: set[str]
) -> Scores:
    """Reject duplicate guesses and invalid judgments instead of silently padding a run."""
    if len(ranking) > 50 or len(set(ranking)) != len(ranking):
        raise ValueError("Invalid submission")
    if not relevant or not critical <= relevant:
        raise ValueError("Invalid judgments")
    hits = [i for i, key in enumerate(ranking, 1) if key in relevant]
    ideal = sum(
        1 / math.log2(i + 1) for i in range(1, min(50, len(relevant)) + 1)
    )
    recall = recall_at(list(ranking), relevant, 50)
    return Scores(
        recall,
        len(hits) / len(ranking) if ranking else 0,
        2 * len(hits) / (len(ranking) + len(relevant)),
        sum(n / rank for n, rank in enumerate(hits, 1)) / len(relevant),
        sum(1 / math.log2(rank + 1) for rank in hits) / ideal,
        recall_at(list(ranking), critical, 50) if critical else None,
        recall >= 0.85,
        recall >= 0.90,
    )
