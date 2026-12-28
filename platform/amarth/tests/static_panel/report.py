"""Micro totals and paired bootstrap intervals for a single method and design."""

from collections import Counter
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from static_panel import Counts, Trial, eligible

type Interval = tuple[float, float] | None


@dataclass(frozen=True)
class Accuracy:
    """Undefined ratios remain absent even for a perfect but ambiguous graph."""

    totals: Counts
    precision: float | None
    recall: float | None
    f1: float | None


@dataclass(frozen=True)
class Summary:
    """Separate fidelity to the upstream package from scientific accuracy."""

    case: int
    method: str
    family: str
    outcomes: dict[str, int]
    adapter_outcomes: dict[str, int]
    reference_outcomes: dict[str, int]
    clean_replay: bool
    recovery_thresholds: bool | None
    skeleton: Accuracy
    accepted_skeleton: Accuracy
    marks: Accuracy
    accepted_marks: Accuracy
    control: Accuracy
    skeleton_f1_interval: Interval
    mark_f1_interval: Interval
    control_difference: Interval
    shd_histogram: dict[int, int]
    skeleton_shd_histogram: dict[int, int]
    unsupported: int
    warnings: int
    elapsed_ns: int


def _accuracy(rows: list[Counts]) -> Accuracy:
    totals = Counts(
        sum(c.tp for c in rows),
        sum(c.fp for c in rows),
        sum(c.fn for c in rows),
    )
    predicted = totals.tp + totals.fp
    expected = totals.tp + totals.fn
    return Accuracy(
        totals,
        totals.tp / predicted if predicted else None,
        totals.tp / expected if expected else None,
        totals.f1(),
    )


def _bootstrap(
    rows: list[Counts], ids: NDArray[np.int64]
) -> NDArray[np.float64]:
    counts = np.asarray(
        [(2 * c.tp, 2 * c.tp + c.fp + c.fn) for c in rows], dtype=np.float64
    ).reshape(-1, 2)
    totals = np.asarray(counts[ids].sum(axis=1), dtype=np.float64)
    numerator = totals[:, 0]
    denominator = totals[:, 1]
    values = np.full(len(ids), np.nan, dtype=np.float64)
    np.divide(numerator, denominator, out=values, where=denominator > 0)
    return values


def _interval(values: NDArray[np.float64]) -> Interval:
    if not np.isfinite(values).all():
        return None
    bounds = np.asarray(np.percentile(values, (2.5, 97.5)), dtype=np.float64)
    return float(bounds.item(0)), float(bounds.item(1))


def _clean(row: Trial, scorable: bool) -> bool:
    if scorable:
        return (
            row.status == "matched"
            and row.adapter_status == row.reference_status == "ok"
            and row.actual is not None
            and row.actual == row.reference
        )
    return (
        row.status == "refused"
        and row.adapter_status == row.reference_status == "skipped"
        and row.actual is None
        and row.reference is None
    )


def summarize(trials: list[Trial]) -> Summary:
    """Resample the same ordered repetition IDs for all methods and controls."""
    if len(trials) != 100:
        raise ValueError("A holdout cell requires exactly 100 repetitions")
    first = trials[0]
    case, method = first.case, first.method
    scorable = eligible(case, method)
    if any(
        (row.case, row.method, row.split, row.repetition)
        != (case, method, 2, i)
        for i, row in enumerate(trials, 1)
    ):
        raise ValueError("Unpaired or missing repetitions")
    scores = [row.score for row in trials if row.score is not None]
    accepted = [
        row.score
        for row in trials
        if row.actual is not None and row.score is not None
    ]
    controls = [row.control for row in trials if row.control is not None]
    if len(scores) != len(controls) or len(scores) != (100 if scorable else 0):
        raise ValueError("Incomplete scores or density controls")
    skeletons = [score.skeleton for score in scores]
    marks = [score.marks for score in scores]
    rng = np.random.default_rng(
        np.random.SeedSequence((20261226, 1, case, first.split, 0))
    )
    ids = (
        rng.integers(len(scores), size=(2000, len(scores)), dtype=np.int64)
        if scores
        else np.empty((2000, 0), dtype=np.int64)
    )
    bootstrap = _bootstrap(skeletons, ids)
    skeleton = _accuracy(skeletons)
    orientation = _accuracy(marks)
    thresholds = None
    if case == 1:
        thresholds = (
            skeleton.f1 is not None
            and skeleton.f1 >= 0.85
            and orientation.f1 is not None
            and orientation.f1 >= 0.80
        )
    outcomes = Counter(row.status.partition(":")[0] for row in trials)
    return Summary(
        case,
        method,
        "PAG" if method == "fci" else "CPDAG",
        dict(outcomes),
        dict(Counter(row.adapter_status.partition(":")[0] for row in trials)),
        dict(Counter(row.reference_status.partition(":")[0] for row in trials)),
        all(_clean(row, scorable) for row in trials),
        thresholds,
        skeleton,
        _accuracy([score.skeleton for score in accepted]),
        orientation,
        _accuracy([score.marks for score in accepted]),
        _accuracy(controls),
        _interval(bootstrap),
        _interval(_bootstrap(marks, ids)),
        _interval(bootstrap - _bootstrap(controls, ids)),
        dict(Counter(score.shd for score in scores)),
        dict(Counter(c.fp + c.fn for c in skeletons)),
        sum(score.unsupported for score in scores),
        sum(len(row.warnings) for row in trials),
        sum(row.elapsed_ns for row in trials),
    )
