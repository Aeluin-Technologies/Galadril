"""Replay a prospective independence check on fresh, independent Gaussian cohorts."""

import json
from collections.abc import Buffer
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from importlib import import_module
from math import sqrt
from typing import Literal, Protocol, runtime_checkable

import numpy as np
from amarth.inquiry import ContrastRequest, Separation
from amarth.observations import Observation, ObservationWindow
from amarth.planning import Basis, review_budget
from amarth.study import (
    Investigation,
    investigate,
    plan_revision,
    review_follow_up,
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


def _quotes(key: str, parent: str, child: str) -> None:
    """Replay two separate costing scenarios, never two confirmatory tests."""
    scenarios: list[dict[str, object]] = []
    for delta, variance in ((1.0, 2.0), (0.1, 1.01)):
        # This fixture has no independent authority. Its fixed prices are
        # illustrative only and never come from simulated responses.
        protocol = (
            "fork-v1/fresh-index-subjects/response-units/one-step/"
            "balanced-complete-gaussian/no-interference/full-compliance"
        )
        basis = Basis(
            profile="fixed_balanced_gaussian_v1",
            parent_run=key,
            parent_sha256=sha256(parent.encode()).hexdigest(),
            child_sha256=sha256(child.encode()).hexdigest(),
            protocol_sha256=sha256(protocol.encode()).hexdigest(),
            minimum_difference=delta,
            variance_upper_bound=variance,
            fixed_cost=17,
            unit_cost=3,
            accounting_unit="credit",
            available=401,
            capacity=128,
        )
        approved = basis.digest()
        reviewed = review_budget(key, parent, child, basis, approved)
        quote = reviewed.quote
        if quote is None or len(reviewed.follow_up.requests) != 1:
            raise ValueError("Missing or repeated measurement quote")
        scenarios.append(
            {
                "binding": approved,
                "protocol": protocol,
                "basis": basis.model_dump(),
                "requests": [
                    r.model_dump() for r in reviewed.follow_up.requests
                ],
                "required": quote.required,
                "cost": quote.cost,
                "missing_units": quote.missing_units,
                "shortfall": quote.shortfall,
                "requires_review": quote.requires_review,
                "provider": quote.design.provider,
                "per_arm": quote.design.per_arm,
                "power": quote.design.power,
                "previous_power": quote.design.previous_power,
            }
        )
    publish("budget.json", json.dumps(scenarios, allow_nan=False).encode())


def _freeze(
    rival: Rival,
) -> tuple[Separation | None, tuple[ContrastRequest, ...]]:
    key = "a" * 64
    parent = investigate(_design(rival, None), _history(1)).model_dump_json()
    spec = _design(rival, key)
    guide = plan_revision(spec, 1.0, parent)
    child = investigate(
        spec, _history(2), predecessor=guide.predecessor, revision_plan=guide
    )
    raw = child.model_dump_json()
    review = review_follow_up(key, parent, raw)
    if review.report != child or len(review.report.dossier.proposals) != 2:
        raise ValueError("Inconsistent transition")
    if rival != "fork" and review.requests:
        raise ValueError("Unexpected escalation of an observational probe")
    if rival == "fork":
        _quotes(key, parent, raw)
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
        return registered, review.requests
    if rival == "fork" and (
        probe.reason != "bounded_search_exhausted"
        or probe.witness is not None
        or probe.alternatives
    ):
        raise ValueError("Expected abstention for equivalent structures")
    return probe.witness, review.requests


@runtime_checkable
class _TwoSample(Protocol):
    def ttest_ind(
        self, a: Vector, b: Vector, *, equal_var: bool, alternative: str
    ) -> object: ...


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


def _equal_law(request: ContrastRequest) -> None:
    """Compare exact population laws using independent disturbance bases."""
    expected = ContrastRequest(
        no_path="fork",
        path_possible="chain",
        treatment="x",
        outcome="y",
        control=-0.5,
        intervention=0.5,
    )
    if request != expected:
        raise ValueError("Unexpected randomized contrast")
    chain = np.array([[1, 0, 0], [1, 1, 0], [1, 1, 1]])
    fork = np.array([[0.5, 1, 0], [1, 0, 0], [1, 0, 1]])
    covariance = chain @ chain.T
    if not np.array_equal(covariance, fork @ np.diag([2, 0.5, 1]) @ fork.T):
        raise ValueError("Unequal observational laws")
    # At zero disturbances, intervening on X shifts M only in the chain.
    delta = request.intervention - request.control
    publish(
        "contrast.json",
        json.dumps(
            {
                "request": request.model_dump(),
                "covariance": covariance.tolist(),
                "mean_differences": {"chain": delta, "fork": 0.0},
            },
            allow_nan=False,
        ).encode(),
    )


def _randomized_panel(
    request: ContrastRequest, stream: int, truth: float
) -> bytes:
    """Probe the registered null, never select a graph from the p-value."""
    stats = import_module("scipy.stats")
    if not isinstance(stats, _TwoSample):
        raise TypeError("Unavailable two-sample test")
    rng = np.random.default_rng(np.random.SeedSequence([_ROOT, stream]))
    levels = np.repeat(
        np.array([request.control, request.intervention], dtype=np.float64),
        _SIZE // 2,
    )
    raw: list[float] = []
    estimates: list[float] = []
    assigned = np.empty(_SIZE, dtype=np.bool_)
    for _ in range(_REPLICATES):
        x = rng.permutation(levels)
        u = rng.standard_normal(_SIZE)
        v = rng.standard_normal(_SIZE)
        m = sqrt(2.0) * u if stream == 6 else x + u
        y = (0.1 if stream == 8 else 1.0) * m + v
        if stream == 9:
            y -= x
        np.equal(x, request.intervention, out=assigned)
        treated = y.compress(assigned)
        np.equal(x, request.control, out=assigned)
        control = y.compress(assigned)
        if treated.size != _SIZE // 2 or control.size != _SIZE // 2:
            raise ValueError("Unbalanced randomized cohort")
        result = stats.ttest_ind(
            treated, control, equal_var=True, alternative="two-sided"
        )
        if not isinstance(result, _Marginal):
            raise TypeError("Unavailable contrast probability")
        p = result.pvalue
        if not isinstance(p, (float, np.float64)) or not 0 <= p <= 1:
            raise ValueError("Invalid contrast probability")
        raw.append(float(p))
        estimates.append(float(treated.mean() - control.mean()))
    count = sum(p < _ALPHA for p in raw)
    row = {
        "stream": stream,
        "seed": _ROOT,
        "n": _SIZE,
        "replicates": _REPLICATES,
        "alpha": _ALPHA,
        "truth": truth,
        "bias": float(np.mean(estimates)) - truth,
        "rejections": count,
        "ci95": binomial_interval(count, _REPLICATES, "exact"),
    }
    print(json.dumps(row, allow_nan=False))
    return (
        json.dumps(
            {**row, "raw_p": raw, "estimates": estimates}, allow_nan=False
        ).encode()
        + b"\n"
    )


def _run() -> None:
    publish("worker.json", json.dumps(sample(), allow_nan=False).encode())
    candidates = (_freeze("collider")[0], _freeze("star")[0])
    passive, requests = _freeze("fork")
    if passive is not None or len(requests) != 1:
        raise ValueError("Unexpected witness for equivalent structures")
    (request,) = requests
    _equal_law(request)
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
    with create("randomized.jsonl") as stream:
        for index, truth in enumerate((0.0, 1.0, 0.1, 0.0), start=6):
            stream.write(_randomized_panel(request, index, truth))
    # Archive all cells even on drift. This checks replay only. Statistical
    # power and model promotion require separate assessments.
    if counts != [46, 196, 1000, 47, 209, 1000]:
        raise ValueError("Frozen cohort regression differs")


if __name__ == "__main__":
    _run()
