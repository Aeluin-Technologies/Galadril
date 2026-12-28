"""Retrospective checks on the already exposed, frozen triad benchmark."""

import json
import struct
from dataclasses import dataclass
from hashlib import sha256
from statistics import fmean
from time import perf_counter_ns

from eskg.capacity.resources import sample
from pydantic import TypeAdapter
from science.evidence import create, publish
from science.registers.checks import Panel, Plan, budget, design, grade
from science.registers.cohorts import ENVIRONMENTS, SUBJECTS
from science.registers.collection import collect
from science.registers.cover import Unverified
from science.registers.grading import responses_for
from science.registers.provider import Provider, train
from science.registers.triad_reader import requests
from science.registers.triads import PROFILES, booking_panel

# Only complete byte-for-byte replays of the original evidence are admitted.
_STREAMS = {
    "stable": "9eb786ae9ff484040b5461ae643c53f4b7b3fdb19b694cfd37eee20844552737",
    "direct_damage": "155a10506e2f254d8652d76981fc36d55b57b941bfbe66e1b1fedbf6190916a1",
    "bridge_damage": "19fbc430d88482b31a87a20965a150b84ac14591a70d538f56c1186ff2bb2a2a",
}


# Ordered 32-byte booking pins and big-endian binary64 factual responses
# extracted from the three original trial files at 626a4043.
_READOUTS = {
    "stable": "e2831090624acad91fbf894cff13a3e6ed248474a2b661dcc922254f7b933e25",
    "direct_damage": "bd9bff27d4079b883e220b3ac5d7709beb501f0c43b053de3c542432431dd760",
    "bridge_damage": "cb27a4d0821d35ea9e4163fa4fe147288b207294a5431ab2571c8fcc5ba5f004",
}


@dataclass(frozen=True, slots=True)
class Review:
    """A withheld result retains every panel and the original denominator."""

    profile: str
    environment: int
    panel: Panel
    plan: Plan | None


def _inputs(profile: str, provider: Provider) -> list[Panel]:
    frames = [booking_panel(profile, i) for i in range(ENVIRONMENTS)]
    roster = tuple(row for frame in frames for row in frame.rows)
    items = requests(roster, provider)
    states, digest = collect(profile, items, roster, {})
    if digest != _STREAMS[profile]:
        raise ValueError("Not the registered stream")
    panels: list[Panel] = []
    readouts = sha256()
    for i, frame in enumerate(frames):
        window = slice(i * SUBJECTS, (i + 1) * SUBJECTS)
        pins = tuple(r.anchor.pin for r in items[window])
        observations = responses_for(pins, frame.truth)
        for pin, value in zip(pins, observations, strict=True):
            readouts.update(bytes.fromhex(pin) + struct.pack(">d", value))
        draws = tuple(r.draws for r in states[window])
        panels.append(Panel(pins, observations, draws))
    if readouts.hexdigest() != _READOUTS[profile]:
        raise ValueError("Unregistered response stream")
    return panels


def _freeze(provider: Provider) -> tuple[list[Review], str]:
    rows: list[Review] = []
    serializer = TypeAdapter(Review)
    digest = sha256()
    with create("plans.jsonl") as stream:
        for profile in PROFILES:
            for i, panel in enumerate(_inputs(profile, provider)):
                try:
                    plan = design(panel)
                except Unverified:
                    plan = None
                review = Review(profile, i, panel, plan)
                raw = serializer.dump_json(review) + b"\n"
                stream.write(raw)
                digest.update(raw)
                rows.append(review)
    if len(rows) != ENVIRONMENTS * len(PROFILES):
        raise ValueError("Incomplete panel")
    return rows, digest.hexdigest()


def _evaluate(profile: str, rows: list[Review]) -> dict[str, object]:
    if [r.environment for r in rows] != list(range(ENVIRONMENTS)):
        raise ValueError("Incomplete design")
    failed = represented = unsupported = wrong = zero_wrong = 0
    random_miss: list[float] = []
    costs = [budget(row.plan) for row in rows]
    outcomes: list[dict[str, object]] = []
    for review in rows:
        plan = review.plan
        frame = booking_panel(profile, review.environment)
        if (
            responses_for(review.panel.pins, frame.truth)
            != review.panel.responses
        ):
            raise ValueError("Unbound measurement")
        truth = tuple(t.assigned for t in frame.truth)
        if plan is None:
            failed += 1
            outcomes.append({"truth": truth, "status": "withheld"})
            continue
        result = grade(review.panel, plan, truth)
        represented += int(result.represented)
        unsupported += int(result.projected is None)
        error = (
            result.projected is not None and result.projected != result.target
        )
        if result.represented and result.projected != result.target:
            raise ValueError("Contradiction on retained support")
        wrong += int(error)
        zero_wrong += int(error and not plan.selected)
        if plan.unresolved_fraction is not None:
            random_miss.append(plan.unresolved_fraction)
        outcomes.append(
            {
                "truth": truth,
                "status": "graded",
                "represented": result.represented,
                "projected": result.projected,
                "target": result.target,
            }
        )
    return {
        "profile": profile,
        "environments": len(rows),
        "failures": failed,
        "ambiguous_solved": len(random_miss),
        "budgets": [n for n, _ in costs],
        "gap_to_full_support": [gap for _, gap in costs],
        "random_unresolved": fmean(random_miss)
        if random_miss and not failed
        else None,
        "represented": represented,
        "unsupported": unsupported,
        "wrong": wrong,
        "wrong_zero_budget": zero_wrong,
        "outcomes": outcomes,
    }


def _run() -> None:
    start = sample()
    before = perf_counter_ns()
    rows, digest = _freeze(train())
    elapsed = perf_counter_ns() - before
    reports = [
        _evaluate(p, [r for r in rows if r.profile == p]) for p in PROFILES
    ]
    publish(
        "checks.json",
        json.dumps(
            {"sha256": digest, "results": reports}, allow_nan=False
        ).encode(),
    )
    publish(
        "worker.json",
        json.dumps(
            {"start": start, "end": sample(), "freeze_ns": elapsed},
            allow_nan=False,
        ).encode(),
    )


if __name__ == "__main__":
    _run()
