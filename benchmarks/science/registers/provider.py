"""Train once on independent bookings and supply the same scores to both arms."""

import json
from dataclasses import dataclass
from hashlib import sha256
from importlib import import_module
from importlib.metadata import version
from math import isclose, isfinite
from typing import Protocol, runtime_checkable

from pydantic import TypeAdapter
from science.registers.cohorts import Comparison, development, tape


@runtime_checkable
class _Library(Protocol):
    def LogisticRegression(self) -> object: ...


@runtime_checkable
class Fittable(Protocol):
    def fit(self, x: list[tuple[int, ...]], y: list[int]) -> object: ...


@runtime_checkable
class Predictor(Protocol):
    def predict_proba(self, x: list[tuple[int, ...]]) -> object: ...

    @property
    def classes_(self) -> object: ...


@runtime_checkable
class _Logistic(Predictor, Protocol):
    @property
    def coef_(self) -> object: ...

    @property
    def intercept_(self) -> object: ...


@runtime_checkable
class _Array(Protocol):
    def tolist(self) -> object: ...


def array_values(raw: object) -> object:
    """Extract the values from an official classifier's fitted array."""
    if not isinstance(raw, _Array):
        raise ValueError("Expected fitted model array")
    return raw.tolist()


@dataclass(frozen=True, slots=True)
class Score:
    """Pinned model prediction and independent algorithm stream."""

    pin: str
    model: str
    probability: float
    seed: int


@dataclass(frozen=True, slots=True)
class Provider:
    """Read-only fitted artifact, including training provenance."""

    implementation: _Logistic
    artifact: bytes

    def predict(self, roster: tuple[Comparison, ...]) -> tuple[Score, ...]:
        """Return one observation-bound prediction per candidate."""
        raw = self.implementation.predict_proba([r.fields() for r in roster])
        matrix = TypeAdapter(list[list[float]]).validate_python(
            array_values(raw), strict=True
        )
        model = sha256(self.artifact).hexdigest()
        scores: list[Score] = []
        for record, (p0, p1) in zip(roster, matrix, strict=True):
            if not (
                0 < p1 < 1 and isclose(p0 + p1, 1.0, abs_tol=1e-14, rel_tol=0)
            ):
                raise ValueError("Invalid pair probabilities")
            seed = int.from_bytes(tape("sampler", record.alias)[:8], "big")
            scores.append(Score(record.pin(), model, p1, seed))
        return tuple(scores)


def train() -> Provider:
    """Fit the registered supervised model before opening evaluation inputs."""
    library = import_module("sklearn.linear_model")
    if version("scikit-learn") != "1.9.1" or not isinstance(library, _Library):
        raise ValueError("Unsupported comparison model")
    model = library.LogisticRegression()
    if not isinstance(model, Fittable):
        raise TypeError("Unavailable logistic regression")
    x, y = development()
    if model.fit(x, y) is not model or not isinstance(model, _Logistic):
        raise TypeError("Unavailable fitted artifact")
    labels = TypeAdapter(list[int]).validate_python(
        array_values(model.classes_), strict=True
    )
    coefficients = TypeAdapter(list[list[float]]).validate_python(
        array_values(model.coef_), strict=True
    )
    intercept = TypeAdapter(list[float]).validate_python(
        array_values(model.intercept_), strict=True
    )
    (weights,) = coefficients
    if (
        labels != [0, 1]
        or len(weights) != 3
        or len(intercept) != 1
        or not all(isfinite(v) for v in weights + intercept)
    ):
        raise ValueError("Changed comparison axes")
    body = {
        "provider": "scikit-learn/1.9.1/LogisticRegression",
        "training": sha256(json.dumps([x, y]).encode()).hexdigest(),
        "labels": labels,
        "weights": weights,
        "intercept": intercept,
    }
    return Provider(
        model, json.dumps(body, sort_keys=True, allow_nan=False).encode()
    )
