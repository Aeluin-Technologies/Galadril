"""Private replay of joint assignment coverage under equal table budgets."""

import json
from dataclasses import dataclass
from hashlib import sha256
from statistics import fmean
from time import perf_counter_ns

from eskg.capacity.resources import percentiles, sample
from pydantic import TypeAdapter
from science.evidence import create, publish
from science.metrics import Comparison, paired
from science.registers.cohorts import ENVIRONMENTS, SUBJECTS, tape
from science.registers.collection import TRIAD_STREAMS, collect
from science.registers.decisions import validate_order
from science.registers.provider import Provider, train
from science.registers.support import Coverage, Projection, project
from science.registers.triad_reader import requests
from science.registers.triads import PROFILES, booking_panel


@dataclass(frozen=True, slots=True)
class Frozen:
    """One roster's alternative designs committed before assignment grading."""

    profile: str
    environment: int
    pins: tuple[str, ...]
    projection: Projection


@dataclass(frozen=True, slots=True)
class Result:
    """Coverage and probability errors with paired changes against sampling."""

    count: int
    hits: int
    gains: int
    losses: int
    mean_tables: float
    mean_omitted: float
    brier: float
    gain: Comparison


def _freeze(
    profile: str, provider: Provider, costs: dict[str, object]
) -> list[Frozen]:
    roster = tuple(
        row
        for i in range(ENVIRONMENTS)
        for row in booking_panel(profile, i).rows
    )
    items = requests(roster, provider)
    states, digest = collect(profile, items, roster, costs)
    if digest != TRIAD_STREAMS[profile]:
        raise ValueError("Unregistered LI stream")
    rows: list[Frozen] = []
    times: list[int] = []
    for i in range(ENVIRONMENTS):
        window = slice(i * SUBJECTS, (i + 1) * SUBJECTS)
        pins = tuple(r.anchor.pin for r in items[window])
        start = perf_counter_ns()
        projection = project(
            tuple(s.exact for s in states[window]),
            tuple(s.draws for s in states[window]),
        )
        times.append(perf_counter_ns() - start)
        rows.append(Frozen(profile, i, pins, projection))
    costs.update(
        stream_sha256=digest,
        projection_ns=percentiles(times),
        total_ns=sum(times),
    )
    return rows


def _summarize(
    truth: list[int],
    sets: list[Coverage],
    baseline: dict[str, float],
    seed: int,
) -> Result:
    hit = {
        str(i): float(mask in view.masks)
        for i, (mask, view) in enumerate(zip(truth, sets, strict=True))
    }
    return Result(
        len(sets),
        int(sum(hit.values())),
        sum(hit[key] > value for key, value in baseline.items()),
        sum(hit[key] < value for key, value in baseline.items()),
        fmean(len(view.masks) for view in sets),
        fmean(view.omitted for view in sets),
        fmean((1 - v.omitted - hit[str(i)]) ** 2 for i, v in enumerate(sets)),
        paired(baseline, hit, seed=seed, draws=10_000),
    )


def _grade(profile: str, rows: list[Frozen]) -> dict[str, Result]:
    if [r.environment for r in rows] != list(range(ENVIRONMENTS)):
        raise ValueError("Incomplete panel")
    truth: list[int] = []
    for row in rows:
        subjects = booking_panel(profile, row.environment).truth
        validate_order(row.pins, tuple(t.pin for t in subjects))
        truth.append(sum(t.assigned << i for i, t in enumerate(subjects)))
    baseline = {
        str(i): float(mask in row.projection.sampled.masks)
        for i, (mask, row) in enumerate(zip(truth, rows, strict=True))
    }
    publish(profile + "_truth.json", json.dumps(truth).encode())
    seed = int.from_bytes(tape("support-v1", profile, "bootstrap")[:8], "big")
    return {
        label: _summarize(truth, sets, baseline, seed)
        for label, sets in (
            ("sampled", [r.projection.sampled for r in rows]),
            ("matched", [r.projection.matched for r in rows]),
            ("ranked", [r.projection.ranked for r in rows]),
        )
    }


def _run() -> None:
    start = sample()
    model = train()
    publish("model.json", model.artifact)
    costs: dict[str, dict[str, object]] = {p: {} for p in PROFILES}
    frozen = {p: _freeze(p, model, costs[p]) for p in PROFILES}
    serializer = TypeAdapter(Frozen)
    digest = sha256()
    with create("support.jsonl") as stream:
        for rows in frozen.values():
            for record in rows:
                raw = serializer.dump_json(record) + b"\n"
                stream.write(raw)
                digest.update(raw)
    reports = {p: _grade(p, frozen[p]) for p in PROFILES}
    summary = TypeAdapter(dict[str, dict[str, Result]]).dump_json(reports)
    publish("results.json", summary)
    worker = {
        "start": start,
        "end": sample(),
        "costs": costs,
        "support_sha256": digest.hexdigest(),
    }
    publish("worker.json", json.dumps(worker, allow_nan=False).encode())
    print(summary.decode(), flush=True)
    print(json.dumps(worker, allow_nan=False), flush=True)


if __name__ == "__main__":
    _run()
