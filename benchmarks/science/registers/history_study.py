"""Private diagnostic on relevance and obsolescence of measurement history."""

import json
from dataclasses import dataclass
from hashlib import sha256
from math import sqrt
from random import Random
from statistics import fmean
from time import perf_counter_ns

from eskg.capacity.resources import sample
from pydantic import TypeAdapter
from science.evidence import create, publish
from science.metrics import paired
from science.registers.cohorts import (
    ENVIRONMENTS,
    SUBJECTS,
    Truth,
    comparison_fields,
    tape,
)
from science.registers.collection import TRIAD_STREAMS, collect
from science.registers.decisions import choice
from science.registers.estimation import Fit, fit
from science.registers.grading import responses_for, summarize
from science.registers.history import HISTORY_SIZE, Counts, adjust, rates
from science.registers.provider import Provider, train
from science.registers.support import Coverage, project
from science.registers.triad_reader import Evidence, requests
from science.registers.triads import (
    EDGES,
    PROFILES,
    Booking,
    booking_panel,
    identity,
)

_DAMAGE = {
    "stable": (0.2, 0.2, 0.2),
    "direct_damage": (0.65, 0.2, 0.2),
    "bridge_damage": (0.2, 0.65, 0.65),
}
_STALE = {
    "stable": "direct_damage",
    "direct_damage": "bridge_damage",
    "bridge_damage": "stable",
}
_METHODS = ("original", "transport", "stale")


@dataclass(frozen=True, slots=True)
class Forecast:
    """Fixed exposure scores, distinct conditional support and historical inputs."""

    agreements: Counts
    damage: tuple[float, ...]
    scores: tuple[float, ...]
    support: Coverage


@dataclass(frozen=True, slots=True)
class Frozen:
    """Complete evidence cut before the release of factual responses."""

    profile: str
    environment: int
    pins: tuple[str, ...]
    forecasts: dict[str, Forecast]


def _history(profile: str, i: int, damage: tuple[float, ...]) -> Counts:
    totals = [[0] * 3 for _ in EDGES]
    for j in range(HISTORY_SIZE):
        prefix = ("history-v1", profile, str(i), str(j))
        rng = Random(tape(*prefix, "identity"))
        state = identity(rng.randrange(2), rng.randrange(3))
        for edge, (a, b) in enumerate(EDGES):
            comparison = comparison_fields(
                Random(tape(*prefix, "field", str(edge))),
                int(state[a] == state[b]),
                damage[edge],
                "",
            )
            for field, equal in enumerate(comparison.fields()):
                totals[edge][field] += equal
    return tuple(tuple(row) for row in totals)


def _predict(
    rows: tuple[Booking, ...],
    states: list[Evidence],
    counts: Counts,
    *,
    update: bool,
) -> Forecast:
    damage = rates(counts) if update else (0.2,) * 3
    laws = tuple(
        adjust(state.exact, row.fields(), damage)
        for state, row in zip(states, rows, strict=True)
    )
    support = project(laws, tuple(s.draws for s in states)).matched
    return Forecast(counts, damage, tuple(sum(p[:2]) for p in laws), support)


def _freeze(
    profile: str, model: Provider, costs: dict[str, object]
) -> list[Frozen]:
    roster = tuple(
        row
        for i in range(ENVIRONMENTS)
        for row in booking_panel(profile, i).rows
    )
    items = requests(roster, model)
    evidence, digest = collect(profile, items, roster, costs)
    if digest != TRIAD_STREAMS[profile]:
        raise ValueError("Unregistered LI stream")
    frozen: list[Frozen] = []
    history_ns = 0
    elapsed = dict.fromkeys(_METHODS, 0)
    for i in range(ENVIRONMENTS):
        span = slice(i * SUBJECTS, (i + 1) * SUBJECTS)
        start = perf_counter_ns()
        current = _history(profile, i, _DAMAGE[profile])
        stale = _history(profile, i, _DAMAGE[_STALE[profile]])
        history_ns += perf_counter_ns() - start
        plans: dict[str, Forecast] = {}
        for method in _METHODS:
            start = perf_counter_ns()
            plans[method] = _predict(
                roster[span],
                evidence[span],
                stale if method == "stale" else current,
                update=method != "original",
            )
            elapsed[method] += perf_counter_ns() - start
        frozen.append(
            Frozen(profile, i, tuple(r.anchor.pin for r in items[span]), plans)
        )
    costs.update(history_generation_ns=history_ns, projection_ns=elapsed)
    return frozen


def _estimate(rows: list[Frozen]) -> dict[str, list[Fit]]:
    if [r.environment for r in rows] != list(range(ENVIRONMENTS)):
        raise ValueError("Incomplete history experiment")
    estimates: dict[str, list[Fit]] = {m: [] for m in _METHODS}
    for r in rows:
        subjects = booking_panel(r.profile, r.environment).truth
        responses = responses_for(r.pins, subjects)
        offset = r.environment % len(_METHODS)
        for method in _METHODS[offset:] + _METHODS[:offset]:
            decisions = tuple(choice(s) for s in r.forecasts[method].scores)
            estimates[method].append(fit(decisions, responses))
    return estimates


def _grade(
    forecasts: list[Forecast],
    truth: list[tuple[Truth, ...]],
    fitted: list[Fit],
    damage: tuple[float, ...],
) -> tuple[dict[str, object], dict[str, float]]:
    result = summarize(truth, fitted)
    hits = 0
    brier: dict[str, float] = {}
    for i, (plan, units) in enumerate(zip(forecasts, truth, strict=True)):
        mask = sum(t.assigned << j for j, t in enumerate(units))
        hits += int(mask in plan.support.masks)
        brier[str(i)] = fmean(
            (p - t.assigned) ** 2
            for p, t in zip(plan.scores, units, strict=True)
        )
    result.update(
        hits=hits,
        omitted=fmean(r.support.omitted for r in forecasts),
        brier=fmean(brier.values()),
        boundary=sum(d in (0.01, 0.99) for r in forecasts for d in r.damage),
        mean_rate=[fmean(r.damage[j] for r in forecasts) for j in range(3)],
        rate_rmse=[
            sqrt(fmean((r.damage[j] - d) ** 2 for r in forecasts))
            for j, d in enumerate(damage)
        ],
    )
    return result, brier


def _evaluate(profile: str, rows: list[Frozen]) -> dict[str, object]:
    fits = _estimate(rows)
    truth = [booking_panel(profile, i).truth for i in range(ENVIRONMENTS)]
    publish(
        profile + "_fits.json",
        TypeAdapter(dict[str, list[Fit]]).dump_json(fits),
    )
    publish(
        profile + "_truth.json",
        TypeAdapter(list[tuple[Truth, ...]]).dump_json(truth),
    )
    scores: dict[str, dict[str, float]] = {}
    results: dict[str, object] = {}
    seed = int.from_bytes(tape("history-v1", profile, "bootstrap")[:8], "big")
    for method in _METHODS:
        result, scores[method] = _grade(
            [r.forecasts[method] for r in rows],
            truth,
            fits[method],
            _DAMAGE[_STALE[profile] if method == "stale" else profile],
        )
        interval = paired(
            scores[method], scores["original"], seed=seed, draws=10_000
        )
        result.update(
            gain=interval.mean,
            lower=interval.lower,
            upper=interval.upper,
            seed=seed,
        )
        results[method] = result
    return results


def _run() -> None:
    start = sample()
    model = train()
    publish("model.json", model.artifact)
    costs: dict[str, dict[str, object]] = {p: {} for p in PROFILES}
    frozen = {p: _freeze(p, model, costs[p]) for p in PROFILES}
    digest = sha256()
    serializer = TypeAdapter(Frozen)
    with create("forecasts.jsonl") as stream:
        for rows in frozen.values():
            for record in rows:
                raw = serializer.dump_json(record) + b"\n"
                stream.write(raw)
                digest.update(raw)
    for profile in PROFILES:
        report = _evaluate(profile, frozen[profile])
        payload = json.dumps({profile: report}, allow_nan=False).encode()
        publish(profile + "_results.json", payload)
        print(payload.decode(), flush=True)
    worker = {
        "start": start,
        "end": sample(),
        "costs": costs,
        "forecasts_sha256": digest.hexdigest(),
    }
    publish("worker.json", json.dumps(worker, allow_nan=False).encode())
    print(json.dumps(worker, allow_nan=False), flush=True)


if __name__ == "__main__":
    _run()
