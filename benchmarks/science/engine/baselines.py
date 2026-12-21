"""Private study baselines independent of the Amarth discovery algorithm."""

from collections.abc import Sequence
from math import isfinite, sqrt

import numpy as np

from science.contracts import Edge, Observation
from science.engine.window import Matrix, matrix


def _fit(design: Matrix, response: Matrix) -> Matrix:
    if len(response) <= design.shape[1]:
        raise ValueError("Insufficient independent samples")
    coefficients, _, rank, _ = np.linalg.lstsq(design, response, rcond=1e-10)
    if rank != design.shape[1] or not np.isfinite(coefficients).all():
        raise ValueError("Unidentified linear baseline")
    return coefficients


def forecast(
    training: Sequence[Observation],
    channel: str,
    horizon: int,
    *,
    order: int = 0,
) -> tuple[float, ...]:
    """Return a recursive OLS forecast or persistence for order zero.

    Raises:
        ValueError: If the fit is unidentified or the budget is exceeded.
    """
    if type(order) is not int or not 0 <= order <= 64:
        raise ValueError("Unsupported autoregressive order")
    if type(horizon) is not int or not 1 <= horizon <= 4096:
        raise ValueError("Unsupported forecast horizon")
    names, values, _ = matrix(training, max(2, 2 * order + 2))
    series = values[:, names.index(channel)]
    if not order:
        return (float(series.flat[-1]),) * horizon

    design = np.ones((len(series) - order, order + 1), dtype=np.float64)
    for lag in range(1, order + 1):
        design[:, lag] = series[order - lag : -lag]
    coefficients = _fit(design, series[order:])
    history = [float(series.flat[i]) for i in range(-order, 0)]
    for _ in range(horizon):
        point = float(coefficients.flat[0]) + sum(
            history[-lag] * float(coefficients.flat[lag])
            for lag in range(1, order + 1)
        )
        if not isfinite(point):
            raise ValueError("Nonfinite prediction")
        history.append(point)
    return tuple(history[order:])


def _parents(
    names: tuple[str, ...], edges: Sequence[Edge]
) -> dict[str, list[tuple[int, int]]]:
    result: dict[str, list[tuple[int, int]]] = {name: [] for name in names}
    if len(edges) > 1024 or len(set(edges)) != len(edges):
        raise ValueError("Excessive or duplicate edges")
    for edge in sorted(edges):
        if edge.target not in names or edge.source not in names:
            raise ValueError("Unknown channel")
        if edge.lag > 64 or (edge.target == edge.source and not edge.lag):
            raise ValueError("Invalid parent")
        result[edge.target].append((names.index(edge.source), edge.lag))
        if len(result[edge.target]) > 32:
            raise ValueError("Excessive conditioning dimension")
    return result


def _design(rows: Matrix, parents: list[tuple[int, int]], start: int) -> Matrix:
    result = np.ones((len(rows) - start, len(parents) + 1), dtype=np.float64)
    for j, (index, lag) in enumerate(parents, 1):
        result[:, j] = rows[start - lag : len(rows) - lag, index]
    return result


def rank_causes(
    training: Sequence[Observation],
    incident: Sequence[Observation],
    edges: Sequence[Edge],
) -> tuple[str, ...]:
    """Rank channels by incident RMS residual relative to healthy fit error.

    Train and incident are independent recordings with the same channels
    and cadence. No response is propagated between recordings. Graph edges
    may be expert-supplied or frozen predictions from a blind training run.

    Raises:
        ValueError: If either recording, graph or regression is inadmissible.
    """
    names, normal, step = matrix(training, 32)
    other, observed, cadence = matrix(incident, 2)
    if names != other or step != cadence:
        raise ValueError("Unmatched channels or cadence")
    parents = _parents(names, edges)
    start = max((edge.lag for edge in edges), default=0)
    if start >= min(len(normal), len(observed)):
        raise ValueError("Missing lag history")
    scores: dict[str, float] = {}
    for j, name in enumerate(names):
        fit = _design(normal, parents[name], start)
        target = normal[start:, j]
        coefficients = _fit(fit, target)
        error = target - fit @ coefficients
        scale = float(np.linalg.norm(error)) / sqrt(len(error))
        if not isfinite(scale) or scale <= 1e-10 * float(
            np.linalg.norm(target, ord=np.inf)
        ):
            raise ValueError("Unidentified residual scale")
        test = _design(observed, parents[name], start)
        residual = observed[start:, j] - test @ coefficients
        score = float(np.linalg.norm(residual)) / sqrt(len(residual)) / scale
        if not isfinite(score):
            raise ValueError("Nonfinite residual score")
        scores[name] = score
    return tuple(sorted(names, key=lambda name: (-scores[name], name)))
