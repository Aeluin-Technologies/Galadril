"""Private missing-factor, root ranking and directed temporal diagnostics."""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum, auto
from statistics import fmean

from science.contracts import Edge
from science.metrics import GraphScore, graph, ranking
from science.metrics.relations import aligned_units


class Disposition(Enum):
    """Detection of a discrepancy, independent of latent cause classification."""

    ALARM = auto()
    CLEAR = auto()
    ABSTAIN = auto()
    FAILED = auto()


@dataclass(frozen=True, slots=True)
class Prediction:
    """One immutable submission with optional event probability, never a p-value."""

    disposition: Disposition
    ranked: tuple[str, ...] = ()
    probability: float | None = None

    def __post_init__(self) -> None:
        if type(self.disposition) is not Disposition:
            raise ValueError("Invalid submission disposition")
        if not self.answered and (self.ranked or self.probability is not None):
            raise ValueError("A missing answer cannot claim a result")
        if self.probability is not None and not 0 <= self.probability <= 1:
            raise ValueError("Expected an event probability")
        if not all(self.ranked) or len(self.ranked) != len(set(self.ranked)):
            raise ValueError("Expected a strict candidate order")

    @property
    def answered(self) -> bool:
        """Whether the worker made a binary commitment."""
        return self.disposition in (Disposition.ALARM, Disposition.CLEAR)


@dataclass(frozen=True, slots=True)
class Reference:
    """Private event and optional root set. Empty roots exclude only ranking."""

    event: bool
    roots: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (
            type(self.event) is not bool
            or not all(self.roots)
            or len(set(self.roots)) != len(self.roots)
        ):
            raise ValueError("Invalid binary reference or root set")


@dataclass(frozen=True, slots=True)
class Reliability:
    """A fixed event-probability bin with its count and empirical frequency."""

    count: int
    predicted: float | None
    observed: float | None


@dataclass(frozen=True, slots=True)
class Evaluation:
    """All denominators retain failures except conditional risk and calibration."""

    population: int
    failures: int
    abstentions: int
    coverage: float
    answered_risk: float | None
    true_alarms: int
    false_alarms: int
    missed: int
    precision: float | None
    recall: float | None
    f1: float | None
    ranked_cases: int
    at1: float | None
    at3: float | None
    brier: float | None
    bins: tuple[Reliability, ...]


def _bin(rows: list[tuple[float, bool]]) -> Reliability:
    if not rows:
        return Reliability(0, None, None)
    return Reliability(
        len(rows), fmean(p for p, _ in rows), fmean(y for _, y in rows)
    )


def evaluate(
    truth: Mapping[str, Reference], sealed: Mapping[str, Prediction]
) -> Evaluation:
    """Score one prespecified event, cohort and shift regime after sealing."""
    aligned_units(truth, sealed)
    failures = abstentions = errors = positives = tp = fp = ranked = at1 = (
        at3
    ) = 0
    losses: list[float] = []
    bins: list[list[tuple[float, bool]]] = [[] for _ in range(10)]
    for key in sorted(truth):
        label, result = truth[key], sealed[key]
        alarm = result.disposition is Disposition.ALARM
        positives += label.event
        tp += alarm and label.event
        fp += alarm and not label.event
        errors += result.answered and alarm != label.event
        failures += result.disposition is Disposition.FAILED
        abstentions += result.disposition is Disposition.ABSTAIN
        if label.roots:
            ranked += 1
            at1 += ranking(label.roots, result.ranked, 1).hit
            at3 += ranking(label.roots, result.ranked, 3).hit
        if (p := result.probability) is not None:
            losses.append((p - label.event) ** 2)
            bins[min(9, int(p * 10))].append((p, label.event))
    n = len(truth)
    answered = n - failures - abstentions
    alarms = tp + fp
    return Evaluation(
        n,
        failures,
        abstentions,
        answered / n,
        errors / answered if answered else None,
        tp,
        fp,
        positives - tp,
        tp / alarms if alarms else None,
        tp / positives if positives else None,
        2 * tp / (alarms + positives) if alarms + positives else None,
        ranked,
        at1 / ranked if ranked else None,
        at3 / ranked if ranked else None,
        fmean(losses) if losses else None,
        tuple(map(_bin, bins)),
    )


@dataclass(frozen=True, slots=True)
class Structure:
    """Full directed scores plus lag matching and distinct-vertex adjacency."""

    directed: GraphScore
    skeleton_f1: float | None
    orientation: float | None
    matched: int
    lag_mae: float | None
    unmatched_truth: int
    unmatched_prediction: int


_MAX_LAGS = 512


def lag_error(left: tuple[int, ...], right: tuple[int, ...]) -> int:
    """Minimum total absolute error over maximum-cardinality lag matches.

    Uncrossing preserves cardinality and cannot increase absolute distance.
    Each prefix minimum either skips the next longer-side lag or matches it.
    """
    if max(len(left), len(right)) > _MAX_LAGS or any(
        x < 0 for x in (*left, *right)
    ):
        raise ValueError("Unsupported lag panel")
    short, long = sorted((sorted(left), sorted(right)), key=len)
    costs = [0] * (len(long) + 1)
    for i, lag in enumerate(short):
        row = [0] * (len(long) + 1)
        for j in range(i, len(long)):
            take = costs[j] + abs(lag - long[j])
            row[j + 1] = take if j == i else min(row[j], take)
        costs = row
    return costs[-1]


type Pair = tuple[str, str]


def _group(
    universe: set[str], edges: tuple[Edge, ...]
) -> dict[Pair, list[int]]:
    result: dict[Pair, list[int]] = {}
    for edge in edges:
        if edge.source not in universe or edge.target not in universe:
            raise ValueError("Unknown channel")
        lags = result.setdefault((edge.source, edge.target), [])
        if len(lags) >= _MAX_LAGS:
            raise ValueError("Unsupported lag panel")
        lags.append(edge.lag)
    return result


def _skeleton(pairs: dict[Pair, list[int]]) -> dict[Pair, set[Pair]]:
    result: dict[Pair, set[Pair]] = {}
    for a, b in pairs:
        if a != b:
            result.setdefault((min(a, b), max(a, b)), set()).add((a, b))
    return result


def structure(
    universe: tuple[str, ...],
    truth: tuple[Edge, ...],
    predicted: tuple[Edge, ...],
) -> Structure:
    """Compare directed layers on aligned aliases. Include self-history in lags."""
    nodes = set(universe)
    if not nodes or not all(nodes) or len(nodes) != len(universe):
        raise ValueError("Expected distinct aligned aliases")
    actual, trial = _group(nodes, truth), _group(nodes, predicted)
    directed = graph(truth, predicted)
    a, b = _skeleton(actual), _skeleton(trial)
    common = a.keys() & b.keys()
    size = len(a) + len(b)
    matched = error = 0
    for pair in actual.keys() & trial.keys():
        left, right = actual[pair], trial[pair]
        matched += min(len(left), len(right))
        error += lag_error(tuple(left), tuple(right))
    return Structure(
        directed,
        2 * len(common) / size if size else None,
        sum(a[k] == b[k] for k in common) / len(common) if common else None,
        matched,
        error / matched if matched else None,
        len(truth) - matched,
        len(predicted) - matched,
    )


@dataclass(frozen=True, slots=True)
class CalibrationRule:
    """Predeclared private gate on answers, conditional errors and probabilities."""

    minimum_coverage: float
    maximum_brier: float
    maximum_risk: float

    def __post_init__(self) -> None:
        if not (
            0 < self.minimum_coverage <= 1
            and 0 <= self.maximum_brier <= 1
            and 0 <= self.maximum_risk <= 1
        ):
            raise ValueError("Invalid calibration thresholds")

    def accepts(self, result: Evaluation) -> bool:
        """Reject omitted probabilities and universal abstention even at zero loss."""
        answers = result.population - result.failures - result.abstentions
        return (
            answers > 0
            and result.coverage >= self.minimum_coverage
            and sum(b.count for b in result.bins) == answers
            and result.answered_risk is not None
            and result.answered_risk <= self.maximum_risk
            and result.brier is not None
            and result.brier <= self.maximum_brier
        )
