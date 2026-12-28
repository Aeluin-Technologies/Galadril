"""Grade sealed raw river predictions on matching station and origin support."""

from dataclasses import dataclass

from science.metrics import Forecast, forecast
from science.river_eval.forward import Prediction
from science.river_eval.inputs import Series


@dataclass(frozen=True)
class Context:
    """Counts before pairing and errors in persistence, AR, VAR order."""

    missing_targets: int
    available: tuple[int, ...]
    metrics: tuple[Forecast, ...] | None


@dataclass(frozen=True)
class Pair:
    """One station and horizon, evaluated on exactly the same origins."""

    station: int
    horizon: int
    paired: int
    old: Context
    new: Context


@dataclass(frozen=True)
class _Point:
    truth: float | None
    values: tuple[float | None, ...]

    def complete(self) -> bool:
        return self.truth is not None and None not in self.values


def _points(
    series: Series,
    predictions: tuple[Prediction, ...],
    station: int,
    horizon: int,
) -> list[_Point]:
    if len(predictions) != (len(series.timestamps) - 128) // 4:
        raise ValueError("Unexpected number of rolling origins")
    points: list[_Point] = []
    for i, reply in enumerate(predictions):
        target = series.values[128 + 4 * i + horizon - 1][station]
        traces = (
            reply.persistence[station],
            reply.ar[station],
            reply.var[station],
        )
        points.append(
            _Point(
                target,
                tuple(
                    None if trace is None else trace[horizon - 1]
                    for trace in traces
                ),
            )
        )
    return points


def _grade(points: list[_Point], mask: list[int]) -> Context:
    available = tuple(
        sum(row.values[i] is not None for row in points) for i in range(3)
    )
    missing = sum(row.truth is None for row in points)
    if not mask:
        return Context(missing, available, None)
    truth = [y for k in mask if (y := points[k].truth) is not None]
    return Context(
        missing,
        available,
        tuple(
            forecast(
                truth,
                [y for k in mask if (y := points[k].values[i]) is not None],
            )
            for i in range(3)
        ),
    )


def paired_scores(
    old: Series,
    new: Series,
    first: tuple[Prediction, ...],
    second: tuple[Prediction, ...],
    station: int,
    horizon: int,
) -> Pair:
    """Grade already verified responses without changing the paired cohort."""
    if station not in range(3) or horizon not in range(1, 5):
        raise ValueError("Unknown station or horizon")
    left = _points(old, first, station, horizon)
    right = _points(new, second, station, horizon)
    mask = [
        i
        for i, (a, b) in enumerate(zip(left, right, strict=True))
        if a.complete() and b.complete()
    ]
    return Pair(
        station, horizon, len(mask), _grade(left, mask), _grade(right, mask)
    )
