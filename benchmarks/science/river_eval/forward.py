"""Fixed-origin requests and predictions for the exposed river regression."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from importlib import import_module
from statistics import median
from typing import Annotated, Protocol, Self, runtime_checkable

import numpy as np
from numpy.typing import NDArray
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    TypeAdapter,
    model_validator,
)

from science.contracts import Observation
from science.engine import forecast
from science.river_eval.inputs import Series

type Cell = FiniteFloat | None
type Row = tuple[Cell, Cell, Cell]
type Points = tuple[FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat]
type Panel = tuple[Points | None, Points | None, Points | None]
type Vector = tuple[FiniteFloat, FiniteFloat, FiniteFloat]
type Plane = tuple[Vector, Vector, Vector]
type Lags = tuple[Plane, Plane, Plane]
type Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
type Array = NDArray[np.float64]
_POINTS = TypeAdapter(Points)
_PANEL = TypeAdapter(Panel)
_LAGS = TypeAdapter(Lags)


class _Message(BaseModel):
    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )


class History(_Message):
    """One anonymous training window, never a target or a future observation."""

    key: Digest
    values: tuple[Row, ...] = Field(min_length=128, max_length=128)

    def digest(self) -> str:
        """Bind the owner-supplied origin key to the ordered training values."""
        return sha256(self.model_dump_json().encode()).hexdigest()


class Prediction(_Message):
    """Station-major four-step traces and all signed VAR lag matrices."""

    request: Digest
    persistence: Panel
    ar: Panel
    var: Panel
    coefs: Lags | None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        """An unavailable multivariate fit affects every station."""
        if any((value is None) != (self.coefs is None) for value in self.var):
            raise ValueError("Partial VAR evidence")
        return self


def histories(series: Series) -> Iterator[History]:
    """Project only complete four-horizon origins, preserving missing cells."""
    stamps = series.timestamps
    start = datetime.fromisoformat(stamps[0])
    if len(stamps) < 132 or any(
        datetime.fromisoformat(t) != start + timedelta(minutes=15 * i)
        for i, t in enumerate(stamps)
    ):
        raise ValueError("Expected a complete quarter-hour grid")
    for end in range(128, len(stamps) - 3, 4):
        yield History.model_validate(
            dict(
                key=sha256(stamps[end - 1].encode()).hexdigest(),
                values=series.values[end - 128 : end],
            )
        )


class _Fit(Protocol):
    @property
    def coefs(self) -> Array: ...
    @property
    def endog_lagged(self) -> Array: ...
    def forecast(self, y: Array, steps: int) -> Array: ...


class _VAR(Protocol):
    def fit(self, *, maxlags: int, trend: str) -> _Fit: ...


@runtime_checkable
class _Library(Protocol):
    def VAR(self, endog: Array) -> _VAR: ...


def _multivariate(history: History) -> tuple[Panel, Lags | None]:
    unavailable: Panel = (None, None, None)
    if any(None in row for row in history.values):
        return unavailable, None
    library = import_module("statsmodels.tsa.vector_ar.var_model")
    if not isinstance(library, _Library):
        raise ImportError("Missing statsmodels VAR")
    data = np.asarray(history.values, dtype=np.float64)
    if any(
        np.count_nonzero(np.ptp(data[i : i + 125], axis=0)) != 3
        for i in range(3)
    ):
        return unavailable, None
    fitted = library.VAR(data).fit(maxlags=3, trend="c")
    if np.linalg.matrix_rank(fitted.endog_lagged) != 10:
        return unavailable, None
    predictions = fitted.forecast(data[-3:], steps=4).T
    return (
        _PANEL.validate_python(predictions.tolist()),
        _LAGS.validate_python(fitted.coefs.tolist()),
    )


def _single(history: History, index: int, order: int) -> Points | None:
    if any(row[index] is None for row in history.values):
        return None
    samples = tuple(
        Observation(i, str(i), (("x0", str(row[index])),))
        for i, row in enumerate(history.values)
    )
    try:
        return _POINTS.validate_python(forecast(samples, "x0", 4, order=order))
    except ValueError as error:
        if str(error) != "Unidentified linear baseline":
            raise
        return None


def predict(history: History) -> Prediction:
    """Apply the existing pilot baselines and statsmodels to one past block."""
    var, coefs = _multivariate(history)
    return Prediction(
        request=history.digest(),
        persistence=(
            _single(history, 0, 0),
            _single(history, 1, 0),
            _single(history, 2, 0),
        ),
        ar=(
            _single(history, 0, 3),
            _single(history, 1, 3),
            _single(history, 2, 3),
        ),
        var=var,
        coefs=coefs,
    )


def verified(
    requests: tuple[History, ...], predictions: tuple[Prediction, ...]
) -> tuple[Prediction, ...]:
    """Require the exact ordered response set, even for refused predictions."""
    if (
        not requests
        or len(requests) != len(predictions)
        or any(
            row.digest() != reply.request
            for row, reply in zip(requests, predictions, strict=True)
        )
    ):
        raise ValueError("Incomplete or reordered forecast archive")
    return predictions


@dataclass(frozen=True)
class Review:
    """A transfer review, without deciding that a mechanism changed."""

    initial: str
    history: str
    as_of: str
    flags: tuple[bool | None, ...]
    status: str


def _shift(old: History, new: History, j: int) -> bool | None:
    reference = [value for row in old.values if (value := row[j]) is not None]
    current = [value for row in new.values if (value := row[j]) is not None]
    if len(reference) != 128 or len(current) != 128:
        return None
    return not min(reference) <= median(current) <= max(reference)


def revision(reference: Series, shift: Series) -> Review:
    """Reconstruct the initial transfer review from pre-forecast data only."""
    if datetime.fromisoformat(reference.timestamps[0]) != datetime(
        2023, 9, 9
    ) or datetime.fromisoformat(shift.timestamps[0]) != datetime(2024, 9, 9):
        raise ValueError("Unmatched years")
    old = next(histories(reference))
    new = next(histories(shift))
    flags = tuple(_shift(old, new, j) for j in range(3))
    status = (
        "review_transfer"
        if any(flags)
        else "inconclusive"
        if None in flags
        else "no_flag"
    )
    return Review(
        old.digest(), new.digest(), shift.timestamps[127], flags, status
    )
