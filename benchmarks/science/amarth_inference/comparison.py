"""Test-only match of fixed-target binary intervention estimates."""

from importlib import import_module
from itertools import product
from math import isfinite
from pathlib import Path
from time import perf_counter_ns
from typing import Annotated, Protocol, runtime_checkable

import networkx as nx
import numpy as np
from pydantic import BaseModel, ConfigDict, Field

Count = Annotated[int, Field(ge=0, le=4096)]
Mass = Annotated[int, Field(gt=0, le=4096)]


class Fixture(BaseModel):
    """One native run, with counts ordered by treatment, baseline and outcome."""

    model_config = ConfigDict(
        frozen=True, strict=True, extra="forbid", allow_inf_nan=False
    )
    counts: Annotated[tuple[Count, ...], Field(min_length=8, max_length=8)]
    masses: tuple[Mass, Mass]
    estimate: Annotated[float, Field(ge=-1, le=1)] | None


def load(path: Path) -> list[Fixture]:
    """Read bounded, validated native output and keep every refusal."""
    with path.open("rb") as stream:
        raw = stream.read(4097)
    if len(raw) > 4096:
        raise ValueError("oversized comparison report")
    cases: list[Fixture] = []
    for line in raw.decode("ascii").splitlines():
        *cells, left, right, value = line.split(",")
        cases.append(
            Fixture(
                counts=tuple(map(int, cells)),
                masses=(int(left), int(right)),
                estimate=None if value == "no_support" else float(value),
            )
        )
    return cases


@runtime_checkable
class _Estimand(Protocol):
    def get_adjustment_set(self) -> object: ...


@runtime_checkable
class _Prediction(Protocol):
    def tolist(self) -> object: ...


def _pair(values: object) -> tuple[float, float]:
    """Accept only two finite, scalar floating-point predictions."""
    if isinstance(values, _Prediction):
        match values.tolist():
            case [float(left), float(right)] if isfinite(left) and isfinite(
                right
            ):
                return left, right
            case _:
                raise ValueError("unexpected predictions")
    raise ValueError("unexpected predictions")


@runtime_checkable
class _Frames(Protocol):
    def DataFrame(self, data: object, *, columns: list[str]) -> object: ...


@runtime_checkable
class _Identification(Protocol):
    def identify_effect(
        self, *, proceed_when_unidentifiable: bool
    ) -> object: ...


@runtime_checkable
class _DoWhy(Protocol):
    def CausalModel(
        self, *, data: object, treatment: str, outcome: str, graph: object
    ) -> object: ...


@runtime_checkable
class _Regression(Protocol):
    def fit(
        self, data: object, /, *, effect_modifier_names: list[str]
    ) -> object: ...
    def interventional_outcomes(
        self, frame: object, action: int, /
    ) -> object: ...


@runtime_checkable
class _Estimators(Protocol):
    def LinearRegressionEstimator(
        self, estimand: object, /, *, need_conditional_estimates: bool
    ) -> object: ...


@runtime_checkable
class _Linear(Protocol):
    def LinearRegression(self) -> object: ...


@runtime_checkable
class _Learners(Protocol):
    def TLearner(self, *, models: object) -> object: ...


@runtime_checkable
class _TreatmentLearner(Protocol):
    def fit(
        self, outcomes: object, treatments: object, /, *, X: object
    ) -> object: ...
    def effect(self, features: object, /, *, T0: int, T1: int) -> object: ...


type Rows = list[tuple[int, int, int]]


def _dowhy(rows: Rows) -> tuple[float, float]:
    frames = import_module("pandas")
    dowhy = import_module("dowhy")
    estimators = import_module(
        "dowhy.causal_estimators.linear_regression_estimator"
    )
    if (
        not isinstance(frames, _Frames)
        or not isinstance(dowhy, _DoWhy)
        or not isinstance(estimators, _Estimators)
    ):
        raise TypeError("incompatible DoWhy imports")
    frame = frames.DataFrame(rows, columns=["A", "W", "Y"])
    graph = nx.DiGraph([("W", "A"), ("W", "Y"), ("A", "Y")])
    model = dowhy.CausalModel(
        data=frame, treatment="A", outcome="Y", graph=graph
    )
    if not isinstance(model, _Identification):
        raise TypeError("missing identification")
    estimand = model.identify_effect(proceed_when_unidentifiable=False)
    if not isinstance(estimand, _Estimand) or estimand.get_adjustment_set() != [
        "W"
    ]:
        raise ValueError("DoWhy changed adjustment set")
    estimator = estimators.LinearRegressionEstimator(
        estimand, need_conditional_estimates=False
    )
    if not isinstance(estimator, _Regression):
        raise TypeError("missing interventional regression")
    estimator.fit(frame, effect_modifier_names=["W"])
    target = frames.DataFrame([(0, 0), (1, 0)], columns=["W", "A"])
    c0, c1 = _pair(estimator.interventional_outcomes(target, 0))
    t0, t1 = _pair(estimator.interventional_outcomes(target, 1))
    return t0 - c0, t1 - c1


def _econml(rows: Rows) -> tuple[float, float]:
    models = import_module("sklearn.linear_model")
    learners = import_module("econml.metalearners")
    if not isinstance(models, _Linear) or not isinstance(learners, _Learners):
        raise TypeError("incompatible EconML imports")
    learner = learners.TLearner(models=models.LinearRegression())
    if not isinstance(learner, _TreatmentLearner):
        raise TypeError("missing treatment learner")
    a, w, y = zip(*rows, strict=True)
    learner.fit(np.array(y), np.array(a), X=np.array(w).reshape(-1, 1))
    return _pair(learner.effect(np.array([[0], [1]]), T0=0, T1=1))


@runtime_checkable
class _Versioned(Protocol):
    __version__: str


def _pinned(name: str, expected: str) -> bool:
    package = import_module(name)
    return isinstance(package, _Versioned) and package.__version__ == expected


def expand(case: Fixture) -> Rows:
    """Apply identical overlap policy before fitting either saturated model."""
    if sum(case.counts) > 4096:
        raise ValueError("row budget")
    for w in (0, 1):
        offset = 2 * w
        control = sum(case.counts[offset : offset + 2])
        treated = sum(case.counts[offset + 4 : offset + 6])
        least = min(control, treated)
        if least < 2 or least * 20 < control + treated:
            if case.estimate is not None:
                raise ValueError("unsupported native point")
            return []
    if case.estimate is None:
        raise ValueError("unexpected refusal")
    rows: Rows = [
        (a, w, y)
        for (a, w, y), n in zip(
            product((0, 1), repeat=3), case.counts, strict=True
        )
        for _ in range(n)
    ]

    return rows


def compare(
    case: Fixture, *, durations: dict[str, int] | None = None
) -> tuple[float, float, float] | None:
    """Compare the same expanded sample, optionally recording stage nanoseconds."""
    start = perf_counter_ns()
    rows = expand(case)
    if not rows or case.estimate is None:
        return None
    expanded = perf_counter_ns()
    if not _pinned("dowhy", "0.14") or not _pinned("econml", "0.17.0"):
        raise ValueError("unqualified dependency revision")
    imported = perf_counter_ns()

    def weighted(pair: tuple[float, float]) -> float:
        return sum(m * p for m, p in zip(case.masses, pair, strict=True)) / sum(
            case.masses
        )

    dowhy = weighted(_dowhy(rows))
    estimated = perf_counter_ns()
    econml = weighted(_econml(rows))
    if durations is not None:
        durations.update(
            expansion=expanded - start,
            import_check=imported - expanded,
            dowhy=estimated - imported,
            econml=perf_counter_ns() - estimated,
        )
    return case.estimate, dowhy, econml
