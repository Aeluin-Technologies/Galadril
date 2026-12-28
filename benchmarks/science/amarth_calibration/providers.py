"""Apply the pinned public adapter and direct provider to separate inputs."""

from collections.abc import Buffer, Hashable
from dataclasses import dataclass
from importlib import import_module
from typing import Protocol, runtime_checkable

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


def adapter(frame: pd.DataFrame, x: list[float]) -> Prediction | None:
    """Use only the public scalar result, including its optional p-value."""
    dag: nx.DiGraph[Hashable] = nx.DiGraph(
        [("T", "Y"), ("X", "Y"), ("W", "Y")]
    )
    estimator = EmbeddingConfounderEstimator(
        discrete_treatment=True, refutation_simulations=0, n_jobs=1
    )
    result = estimator.estimate_effect(
        frame, "T", "Y", dag=dag, pre_treatment_modifier="X", contrast=(0.0, 1.0)
    )
    if result is None:
        return None
    if (
        result.treatment != "T"
        or result.outcome != "Y"
        or result.modifier_slope is None
    ):
        raise ValueError("Missing or substituted scalar contrast")
    estimate = Estimate(
        mean=result.ate, slope=result.modifier_slope, p=result.p_value
    )
    center = float(frame["X"].mean())
    return Prediction(estimate=estimate, effects=estimate.predict(x, center=center))


@runtime_checkable
class _LinearDML(Protocol):
    def fit(
        self, *, Y: object, T: object, X: object, W: None, inference: str
    ) -> object: ...
    def effect(self, X: Matrix, *, T0: int, T1: int) -> object: ...
    def effect_interval(
        self, X: Matrix, *, T0: int, T1: int, alpha: float
    ) -> object: ...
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
class _Inference(Protocol):
    def pvalue(self) -> object: ...
    def conf_int_mean(self, *, alpha: float) -> object: ...


def _vector(raw: object, size: int) -> Matrix:
    if isinstance(raw, Buffer) and memoryview(raw).format == "d":
        values = np.asarray(memoryview(raw), dtype=np.float64)
    elif type(raw) is float:
        values = np.array([raw], dtype=np.float64)
    else:
        raise ValueError("Unexpected provider dtype")
    shapes = {(size,), (size, 1)}
    if size == 1:
        shapes.add(())
    if values.shape not in shapes or not np.isfinite(values).all():
        raise ValueError("Invalid effect axis or nonfinite result")
    return values.ravel()


def _interval(raw: object) -> Bounds:
    match raw:
        case (lower, upper):
            return float(_vector(lower, 1).item()), float(_vector(upper, 1).item())
        case _:
            raise ValueError("Expected two interval bounds")


def _point_interval(model: _LinearDML, x: float) -> Bounds:
    point = np.array([[x]], dtype=np.float64)
    return _interval(model.effect_interval(point, T0=0, T1=1, alpha=0.05))


def direct(frame: pd.DataFrame, x: list[float]) -> Prediction:
    """Replay the actual 2,000-row configuration without calling adapter helpers."""
    package = import_module("econml.dml")
    if not isinstance(package, _Factory):
        raise TypeError("Expected EconML LinearDML")
    regressor = lgb.LGBMRegressor(
        n_estimators=32, max_depth=3, num_leaves=7, min_child_samples=40,
        learning_rate=0.05, n_jobs=1, verbose=-1,
    )
    classifier = lgb.LGBMClassifier(
        n_estimators=32, max_depth=3, num_leaves=7, min_child_samples=40,
        learning_rate=0.05, n_jobs=1, verbose=-1,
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
    model.fit(
        Y=frame["Y"], T=frame[["T"]], X=modifiers, W=None, inference="auto"
    )
    train = modifiers.to_numpy(dtype=np.float64)
    test = np.asarray(x, dtype=np.float64).reshape(-1, 1)
    observed = _vector(model.effect(train, T0=0, T1=1), len(frame))
    held_out = _vector(model.effect(test, T0=0, T1=1), len(x))
    points = np.array([[-0.5], [0.5]], dtype=np.float64)
    low, high = _vector(model.effect(points, T0=0, T1=1), 2)
    inference = model.ate_inference(train, T0=0, T1=1)
    if not isinstance(inference, _Inference):
        raise TypeError("Unsupported population inference")
    estimate = Estimate(
        mean=float(observed.mean()),
        slope=float(high - low),
        p=float(_vector(inference.pvalue(), 1).item()),
        interval=_interval(inference.conf_int_mean(alpha=0.05)),
        low=_point_interval(model, -0.5),
        high=_point_interval(model, 0.5),
    )
    return Prediction(estimate=estimate, effects=[float(v) for v in held_out])
