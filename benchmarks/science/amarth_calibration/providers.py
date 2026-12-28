"""Apply the pinned public adapter and direct provider to separate inputs."""

from collections.abc import Buffer, Callable, Hashable
from dataclasses import dataclass
from importlib import import_module
from time import perf_counter_ns
from typing import Protocol, TypeIs, runtime_checkable

import lightgbm as lgb
import networkx as nx
import numpy as np
import pandas as pd
from amarth import EmbeddingConfounderEstimator

from science.amarth_calibration.scoring import Bounds, Estimate

type Matrix = np.ndarray[tuple[int, ...], np.dtype[np.float64]]


@dataclass(frozen=True, kw_only=True)
class Prediction:
    """One estimated contrast and its ordered held-out predictions."""

    estimate: Estimate
    effects: list[float]
    call_ns: int | None = None
    extraction_ns: int | None = None


def adapter(
    frame: pd.DataFrame, x: list[float], *, intervals: bool = False
) -> Prediction | None:
    """Keep the original point-only profile distinct from the interval study."""
    points = (-0.5, 0.5) if intervals else ()
    dag: nx.DiGraph[Hashable] = nx.DiGraph([("T", "Y"), ("X", "Y"), ("W", "Y")])
    estimator = EmbeddingConfounderEstimator(
        discrete_treatment=True, refutation_simulations=0, n_jobs=1
    )
    start = perf_counter_ns()
    result = estimator.estimate_effect(
        frame,
        "T",
        "Y",
        dag=dag,
        pre_treatment_modifier="X",
        contrast=(0.0, 1.0),
        interval_design="randomized_binary" if intervals else None,
        interval_modifiers=points,
    )
    returned = perf_counter_ns()
    if result is None:
        return None
    if (
        result.treatment != "T"
        or result.outcome != "Y"
        or result.modifier_slope is None
    ):
        raise ValueError("Missing or substituted scalar contrast")
    errors: list[str] = []
    mean_ci = low = high = None
    if intervals:
        mean_ci = result.observed_mean_ci95
        if mean_ci is None:
            errors.append("mean.unavailable")
        # A None in the public response cannot distinguish insufficient
        # support from a provider error. Never impute it from the other fit.
        if tuple(xi for xi, _ in result.modifier_ci95) != points:
            errors.append("points.substituted")
        else:
            low, high = (bounds for _, bounds in result.modifier_ci95)
            if low is None:
                errors.append("low.unavailable")
            if high is None:
                errors.append("high.unavailable")
    estimate = Estimate(
        mean=result.ate,
        slope=result.modifier_slope,
        p=result.p_value,
        interval=mean_ci,
        low=low,
        high=high,
        inference_errors=tuple(errors),
    )
    center = float(frame["X"].mean())
    return Prediction(
        estimate=estimate,
        effects=estimate.predict(x, center=center),
        call_ns=returned - start,
        extraction_ns=perf_counter_ns() - returned,
    )


@runtime_checkable
class _LinearDML(Protocol):
    def fit(
        self, *, Y: object, T: object, X: object, W: None, inference: str
    ) -> object: ...
    def effect(self, X: Matrix, *, T0: int, T1: int) -> object: ...


@runtime_checkable
class _Pointwise(Protocol):
    def effect_interval(
        self, X: Matrix, *, T0: int, T1: int, alpha: float
    ) -> object: ...


@runtime_checkable
class _Population(Protocol):
    def ate_inference(self, X: Matrix, *, T0: int, T1: int) -> object: ...


@runtime_checkable
class _Factory(Protocol):
    def LinearDML(
        self,
        *,
        model_y: object,
        model_t: object,
        discrete_treatment: bool,
        linear_first_stages: bool,
        cv: int,
        random_state: int,
        use_ray: bool,
    ) -> object: ...


@runtime_checkable
class _Test(Protocol):
    def pvalue(self) -> object: ...


@runtime_checkable
class _MeanInterval(Protocol):
    def conf_int_mean(self, *, alpha: float) -> object: ...


def _vector(raw: object, size: int) -> Matrix:
    if np.ma.isMaskedArray(raw):
        raise ValueError("Masked provider result")
    if isinstance(raw, Buffer) and memoryview(raw).format == "d":
        values = np.asarray(memoryview(raw), dtype=np.float64)
    elif type(raw) is float:
        values = np.array([raw], dtype=np.float64)
    else:
        raise ValueError("Unexpected provider dtype")
    shapes: set[tuple[int, ...]] = {(size,), (size, 1)}
    if size == 1:
        shapes.add(())
    if values.shape not in shapes or not np.isfinite(values).all():
        raise ValueError("Invalid effect axis or nonfinite result")
    return values.ravel()


def _sequence(raw: object) -> TypeIs[tuple[object, ...] | list[object]]:
    return isinstance(raw, (tuple, list))


def _interval(raw: object) -> Bounds:
    if not _sequence(raw) or len(raw) != 2:
        raise ValueError("Expected two interval bounds")
    lo = float(_vector(raw[0], 1).item())
    hi = float(_vector(raw[1], 1).item())
    if lo > hi:
        raise ValueError("Reversed confidence interval")
    return lo, hi


def _optional[T](
    errors: list[str], field: str, extract: Callable[[], T]
) -> T | None:
    """Retain valid sibling fields on a provider failure or malformed axis."""
    try:
        return extract()
    except Exception as exc:
        errors.append(f"{field}.{type(exc).__name__}")
        return None


def _population(model: _LinearDML, train: Matrix) -> object:
    if not isinstance(model, _Population):
        raise TypeError("Unavailable population inference")
    inference = model.ate_inference(train, T0=0, T1=1)
    if inference is None:
        raise ValueError("Absent population inference")
    return inference


def _p_value(inference: object) -> float:
    if not isinstance(inference, _Test):
        raise TypeError("Unavailable probability")
    probability = float(_vector(inference.pvalue(), 1).item())
    if not 0 <= probability <= 1:
        raise ValueError("Invalid probability")
    return probability


def _mean_interval(inference: object) -> Bounds:
    if not isinstance(inference, _MeanInterval):
        raise TypeError("Unavailable mean interval")
    return _interval(inference.conf_int_mean(alpha=0.05))


def _point_interval(model: _LinearDML, x: float) -> Bounds:
    if not isinstance(model, _Pointwise):
        raise TypeError("Unavailable pointwise inference")
    point = np.array([[x]], dtype=np.float64)
    return _interval(model.effect_interval(point, T0=0, T1=1, alpha=0.05))


def direct(frame: pd.DataFrame, x: list[float]) -> Prediction:
    """Replay the actual 2,000-row configuration without calling adapter helpers."""
    package = import_module("econml.dml")
    if not isinstance(package, _Factory):
        raise TypeError("Expected EconML LinearDML")
    regressor = lgb.LGBMRegressor(
        n_estimators=32,
        max_depth=3,
        num_leaves=7,
        min_child_samples=40,
        learning_rate=0.05,
        n_jobs=1,
        verbose=-1,
    )
    classifier = lgb.LGBMClassifier(
        n_estimators=32,
        max_depth=3,
        num_leaves=7,
        min_child_samples=40,
        learning_rate=0.05,
        n_jobs=1,
        verbose=-1,
    )
    model = package.LinearDML(
        model_y=regressor,
        model_t=classifier,
        discrete_treatment=True,
        linear_first_stages=False,
        cv=2,
        random_state=0,
        use_ray=False,
    )
    if not isinstance(model, _LinearDML):
        raise TypeError("Unsupported LinearDML contract")
    modifiers = frame[["X"]]
    start = perf_counter_ns()
    model.fit(
        Y=frame["Y"], T=frame[["T"]], X=modifiers, W=None, inference="auto"
    )
    fitted = perf_counter_ns()
    train = modifiers.to_numpy(dtype=np.float64)
    test = np.asarray(x, dtype=np.float64).reshape(-1, 1)
    observed = _vector(model.effect(train, T0=0, T1=1), len(frame))
    held_out = _vector(model.effect(test, T0=0, T1=1), len(x))
    points = np.array([[-0.5], [0.5]], dtype=np.float64)
    levels = _vector(model.effect(points, T0=0, T1=1), 2)
    errors: list[str] = []
    inference = _optional(
        errors, "population", lambda: _population(model, train)
    )
    p = interval = None
    if inference is not None:
        p = _optional(errors, "p", lambda: _p_value(inference))
        interval = _optional(errors, "mean", lambda: _mean_interval(inference))
    estimate = Estimate(
        mean=float(observed.mean()),
        slope=float(levels.item(1) - levels.item(0)),
        p=p,
        interval=interval,
        low=_optional(errors, "low", lambda: _point_interval(model, -0.5)),
        high=_optional(errors, "high", lambda: _point_interval(model, 0.5)),
        inference_errors=tuple(errors),
    )
    return Prediction(
        estimate=estimate,
        effects=[float(held_out.item(i)) for i in range(held_out.size)],
        call_ns=fitted - start,
        extraction_ns=perf_counter_ns() - fitted,
    )
