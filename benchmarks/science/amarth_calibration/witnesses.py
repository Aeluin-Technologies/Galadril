"""Replay a prospective independence check on fresh, independent Gaussian cohorts."""

import json
from collections.abc import Buffer
from datetime import UTC, datetime, timedelta
from importlib import import_module
from typing import Literal, Protocol, runtime_checkable

import numpy as np
from amarth.inquiry import Separation
from amarth.observations import Observation, ObservationWindow
from amarth.study import (
    Investigation,
    investigate,
    plan_revision,
    replay_revision,
)
from eskg.capacity.resources import sample
from pydantic import BaseModel

from science.amarth_calibration.scoring import binomial_interval
from science.evidence import create, publish

type Rival = Literal["collider", "star", "fork"]
type Vector = np.ndarray[tuple[int, ...], np.dtype[np.float64]]

_ROOT = 6229051
_SIZE = 128
_REPLICATES = 1000
_ALPHA = 0.05


def _design(rival: Rival, previous: str | None) -> Investigation:
    edges = {
        "collider": ("xm", "ym"),
        "star": ("xm", "xy"),
        "fork": ("mx", "my"),
    }
    return Investigation.model_validate(
        {
            "version": 1,
            "variables": [{"name": v, "feature": f"sensor.{v}"} for v in "xmy"],
            "treatment": "x",
            "outcome": "y",
            "control": -0.5,
            "intervention": 0.5,
            "previous_run": previous,
            "graphs": [
                {
                    "name": label,
                    "assumptions": [
                        "linear_additive",
                        "independent_errors",
                        "causal_sufficiency",
                    ],
                    "edges": [{"source": a, "target": b} for a, b in links],
                }
                for label, links in (
                    ("chain", ("xm", "my")),
                    (rival, edges[rival]),
                )
            ],
        }
    )


def _history(day: int) -> ObservationWindow:
    """Keep both study windows disjoint from the evaluation streams."""
    start = datetime(2026, 1, day, tzinfo=UTC)
    step = timedelta(seconds=1)
    rng = np.random.default_rng(day)
    observations: list[Observation] = []
    for i in range(64):
        x = rng.standard_normal()
        em = rng.standard_normal()
        ey = rng.standard_normal()
        m = x + em
        observations.append(
            Observation(
                observation_id=f"{day}.{i}",
                graph_node_id="id",
                observed_at=start + step * i,
                observation_type="sensor",
                scalar_values={"x": x, "m": m, "y": 0.6 * m + ey},
            )
        )
    return ObservationWindow(
        start=start,
        end=start + 64 * step,
        bucket=step,
        observations=tuple(observations),
    )


def _freeze(rival: Rival) -> Separation | None:
    key = "a" * 64
    parent = investigate(_design(rival, None), _history(1)).model_dump_json()
    spec = _design(rival, key)
    guide = plan_revision(spec, 1.0, parent)
    child = investigate(
        spec, _history(2), predecessor=guide.predecessor, revision_plan=guide
    )
    raw = child.model_dump_json()
    if replay_revision(key, parent, raw) != child:
        raise ValueError("Inconsistent transition")
    publish(
        f"{rival}.json",
        json.dumps({"key": key, "parent": parent, "child": raw}).encode(),
    )
    (probe,) = guide.probes
    if guide.version != 2:
        raise ValueError("Expected an unranked measurement plan")
    if rival == "star":
        # The registered experiment addresses the implication of the star.
        # Its reciprocal belongs in the dossier, never in the rejection count.
        registered = Separation(
            variables=("m", "y"), given=("x",), implied_by="star"
        )
        reciprocal = Separation(
            variables=("x", "y"), given=("m",), implied_by="chain"
        )
        if (
            probe.reason != "unranked_alternatives"
            or probe.witness is not None
            or len(probe.alternatives) != 2
            or registered not in probe.alternatives
            or reciprocal not in probe.alternatives
        ):
            raise ValueError("Unexpected conditional measurement set")
        return registered
    if rival == "fork" and (
        probe.reason != "bounded_search_exhausted"
        or probe.witness is not None
        or probe.alternatives
    ):
        raise ValueError("Expected abstention for equivalent structures")
    return probe.witness


@runtime_checkable
class _Pearson(Protocol):
    def pearsonr(self, x: Vector, y: Vector) -> object: ...


@runtime_checkable
class _Regression(Protocol):
    def OLS(self, endog: Vector, exog: Vector) -> object: ...


@runtime_checkable
class _Model(Protocol):
    def fit(self) -> object: ...


@runtime_checkable
class _Marginal(Protocol):
    @property
    def pvalue(self) -> object: ...


class _Conditional(BaseModel):
    """Read the dynamic statsmodels wrapper before validating its coefficient axis."""

    pvalues: object


def _test(witness: Separation, x: Vector, m: Vector, y: Vector) -> float:
    """Reject an unplanned contrast rather than testing a different hypothesis."""
    if witness == Separation(
        variables=("x", "y"), given=(), implied_by="collider"
    ):
        stats = import_module("scipy.stats")
        if not isinstance(stats, _Pearson):
            raise TypeError("Unavailable Pearson test")
        marginal = stats.pearsonr(x, y)
        if not isinstance(marginal, _Marginal):
            raise TypeError("Unavailable marginal probability")
        p = marginal.pvalue
        if isinstance(p, (float, np.float64)) and 0 <= p <= 1:
            return float(p)
    elif witness == Separation(
        variables=("m", "y"), given=("x",), implied_by="star"
    ):
        regression = import_module("statsmodels.regression.linear_model")
        if not isinstance(regression, _Regression):
            raise TypeError("Unavailable conditional test")
        model = regression.OLS(y, np.column_stack((np.ones(_SIZE), x, m)))
        if not isinstance(model, _Model):
            raise TypeError("Unavailable regression")
        conditional = _Conditional.model_validate(
            model.fit(), from_attributes=True
        )
        values = conditional.pvalues
        if isinstance(values, Buffer) and memoryview(values).format == "d":
            probabilities = np.asarray(memoryview(values), dtype=np.float64)
            if (
                probabilities.shape != (3,)
                or not np.isfinite(probabilities).all()
            ):
                raise ValueError("Invalid coefficient axis")
            probability = float(probabilities.item(2))
            if 0 <= probability <= 1:
                return probability
    raise ValueError("Unexpected implication or invalid probability")


def _panel(
    witness: Separation, slope: float | None, stream: int
) -> tuple[bytes, int]:
    rng = np.random.default_rng(np.random.SeedSequence([_ROOT, stream]))
    raw: list[float] = []
    for _ in range(_REPLICATES):
        x = rng.standard_normal(_SIZE)
        em = rng.standard_normal(_SIZE)
        ey = rng.standard_normal(_SIZE)
        if slope is not None:
            m = x + em
            y = slope * m + ey
        elif witness.implied_by == "collider":
            y = ey
            m = x + y + em
        else:
            m = x + em
            y = x + ey
        raw.append(_test(witness, x, m, y))
    count = sum(p < _ALPHA for p in raw)
    row = {
        "rival": witness.implied_by,
        "truth": witness.implied_by if slope is None else "chain",
        "slope": slope,
        "stream": stream,
        "seed": _ROOT,
        "n": _SIZE,
        "replicates": _REPLICATES,
        "alpha": _ALPHA,
        "rejections": count,
        "ci95": binomial_interval(count, _REPLICATES, "exact"),
    }
    print(json.dumps(row))
    return json.dumps(
        {**row, "raw_p": raw}, allow_nan=False
    ).encode() + b"\n", count


def _run() -> None:
    publish("worker.json", json.dumps(sample(), allow_nan=False).encode())
    candidates = (_freeze("collider"), _freeze("star"))
    if _freeze("fork") is not None:
        raise ValueError("Unexpected witness for equivalent structures")
    counts: list[int] = []
    with create("pvalues.jsonl") as stream:
        for i, (decision, expected) in enumerate(
            zip(candidates, ("collider", "star"), strict=True)
        ):
            if decision is None or decision.implied_by != expected:
                raise ValueError("Missing or reversed witness")
            for j, slope in enumerate((None, 0.1, 0.6)):
                record, count = _panel(decision, slope, 3 * i + j)
                stream.write(record)
                counts.append(count)
    # Archive all cells even on drift. This checks replay only. Statistical
    # power and model promotion require separate assessments.
    if counts != [46, 196, 1000, 47, 209, 1000]:
        raise ValueError("Frozen cohort regression differs")


if __name__ == "__main__":
    _run()
