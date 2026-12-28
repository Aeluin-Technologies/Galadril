"""Information-matched controls with a complete, frozen prediction surface."""

import json
from dataclasses import dataclass
from hashlib import sha256
from importlib import import_module
from importlib.metadata import version
from itertools import product
from math import isclose
from typing import Protocol, runtime_checkable

from pydantic import TypeAdapter
from science.registers.provider import Fittable, Predictor, array_values
from science.registers.triads import Booking, training_panel


@runtime_checkable
class _Ensemble(Protocol):
    def HistGradientBoostingClassifier(
        self, *, random_state: int, early_stopping: bool
    ) -> object: ...


@dataclass(frozen=True, slots=True)
class Flat:
    """Direct and matched predictions in lexicographic bit-pattern order."""

    provider: str
    training_sha256: str
    direct: tuple[float, ...]
    full: tuple[float, ...]

    def predict(self, booking: Booking) -> tuple[float, float]:
        """Only the registered agreement indicators enter the lookup."""
        values = booking.fields()
        if len(values) != 9 or len(booking.direct.fields()) != 3:
            raise ValueError("Invalid feature vector")
        bits = "".join(str(v) for v in values)
        return self.direct[int(bits[:3], 2)], self.full[int(bits, 2)]


def _surface(
    lib: _Ensemble, x: list[tuple[int, ...]], y: list[int], width: int
) -> tuple[float, ...]:
    classifier = lib.HistGradientBoostingClassifier(
        random_state=0, early_stopping=False
    )
    if (
        not isinstance(classifier, Fittable)
        or classifier.fit(x, y) is not classifier
        or not isinstance(classifier, Predictor)
    ):
        raise ValueError("Unavailable matched control")
    labels = TypeAdapter(list[int]).validate_python(
        array_values(classifier.classes_), strict=True
    )
    alphabet: tuple[int, ...] = (0, 1)
    patterns: list[tuple[int, ...]] = list(product(alphabet, repeat=width))
    raw = classifier.predict_proba(patterns)
    matrix = TypeAdapter(list[list[float]]).validate_python(
        array_values(raw), strict=True
    )
    if labels != [0, 1] or len(matrix) != len(patterns):
        raise ValueError("Unexpected prediction axes")
    result: list[float] = []
    for p0, p1 in matrix:
        if not (
            0 <= p0 <= 1
            and 0 <= p1 <= 1
            and isclose(p0 + p1, 1.0, rel_tol=0, abs_tol=1e-14)
        ):
            raise ValueError("Invalid comparison probabilities")
        result.append(p1)
    return tuple(result)


def train_flat() -> Flat:
    """Fit once under the original label budget before accessing evaluation."""
    lib = import_module("sklearn.ensemble")
    if version("scikit-learn") != "1.9.1" or not isinstance(lib, _Ensemble):
        raise ValueError("Unsupported comparison model")
    x, y = training_panel()
    digest = sha256(json.dumps([x, y]).encode()).hexdigest()
    return Flat(
        "scikit-learn/1.9.1/HistGradientBoostingClassifier",
        digest,
        _surface(lib, [r[:3] for r in x], y, 3),
        _surface(lib, x, y, 9),
    )
