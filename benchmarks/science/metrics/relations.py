"""Private diagnostics for directed graphs, entity clusters and ranked causes."""

from collections import Counter
from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from statistics import fmean

from science.contracts import Edge


@dataclass(frozen=True)
class Detection:
    """Positive counts and rates. A zero denominator gives an undefined rate."""

    tp: int
    fp: int
    fn: int
    precision: float | None
    recall: float | None
    f1: float | None


def _counts(tp: int, guesses: int, positives: int) -> Detection:
    return Detection(
        tp,
        guesses - tp,
        positives - tp,
        tp / guesses if guesses else None,
        tp / positives if positives else None,
        2 * tp / (guesses + positives) if guesses + positives else None,
    )


@dataclass(frozen=True)
class GraphScore:
    """Directed topology with unit-cost reversals and exact lag diagnostics."""

    topology: Detection
    temporal: Detection
    shd: int
    matched_delays: int
    delay_mae: float | None


type Pair = tuple[str, str]


def _delays(edges: Iterable[Edge]) -> dict[Pair, set[int]]:
    grouped: dict[Pair, set[int]] = {}
    for edge in edges:
        delays = grouped.setdefault((edge.source, edge.target), set())
        if edge.lag in delays:
            raise ValueError("Duplicate directed lag")
        delays.add(edge.lag)
    return grouped


def graph(truth: Iterable[Edge], predicted: Iterable[Edge]) -> GraphScore:
    """Score each directed pair once and count a wrong lag as a temporal miss.

    Supply edges on one aligned node universe and a common sample cadence.
    Multi-lag pairs count in exact temporal scores but have ambiguous delay.
    """
    actual, trial = _delays(truth), _delays(predicted)
    common = actual.keys() & trial.keys()
    topology = _counts(len(common), len(trial), len(actual))
    temporal = _counts(
        sum(len(actual[key] & trial[key]) for key in common),
        sum(map(len, trial.values())),
        sum(map(len, actual.values())),
    )
    added = trial.keys() - actual.keys()
    removed = actual.keys() - trial.keys()
    reversals = sum((v, u) in removed for u, v in added)
    errors = [
        abs(min(actual[key]) - min(trial[key]))
        for key in common
        if len(actual[key]) == len(trial[key]) == 1
    ]
    return GraphScore(
        topology,
        temporal,
        len(added) + len(removed) - reversals,
        len(errors),
        fmean(errors) if errors else None,
    )


def _pairs[T: Hashable](labels: Iterable[T]) -> int:
    return sum(n * (n - 1) // 2 for n in Counter(labels).values())


def aligned_units[T](
    truth: Mapping[str, T], predicted: Mapping[str, T]
) -> None:
    """Reject missing, extra or anonymous units before comparing results."""
    if not truth or truth.keys() != predicted.keys() or not all(truth):
        raise ValueError("Require the same nonempty evaluation units")


def identity(
    truth: Mapping[str, str], predicted: Mapping[str, str]
) -> Detection:
    """Compare unordered co-cluster pairs without relying on cluster names."""
    aligned_units(truth, predicted)
    if not all(truth.values()) or not all(predicted.values()):
        raise ValueError("Empty cluster label")
    return _counts(
        _pairs((truth[key], predicted[key]) for key in truth),
        _pairs(predicted.values()),
        _pairs(truth.values()),
    )


@dataclass(frozen=True)
class Ranking:
    """One incident with a fixed cutoff, allowing multiple reference causes."""

    hit: bool
    reciprocal_rank: float
    recall: float


def ranking(truth: Iterable[str], predicted: Sequence[str], k: int) -> Ranking:
    """Score the first k positions, treating absent causes as misses."""
    references = tuple(truth)
    labels = set(references)
    if not labels or len(references) != len(labels) or not all(labels):
        raise ValueError("Expected distinct reference causes")
    if len(predicted) != len(set(predicted)) or not all(predicted) or k < 1:
        raise ValueError("Expected a strict ranking and positive cutoff")
    hits = [i for i, name in enumerate(predicted[:k], 1) if name in labels]
    return Ranking(
        bool(hits), 1 / min(hits) if hits else 0.0, len(hits) / len(labels)
    )
