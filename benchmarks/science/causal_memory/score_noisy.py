"""Exact scoring of noisy direct inspections with a frozen nominal forecaster.

A path is the union of five simple directed paths. The two unused reverse
directions at the endpoints and all other arcs entering x or leaving y cannot
affect this target. Only inspection responses can update a forecast.
"""

import json
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from itertools import permutations
from typing import Final

_WORLDS: Final = range(128)
_PAIRS: Final = frozenset(permutations(range(4), 2))
_BRANCHES: Final = ("prior", "adaptive", "fixed")
type Population = Counter[tuple[int, int]]
type Events = Counter[tuple[Fraction, Fraction, int, int]]


@dataclass(frozen=True)
class _Plan:
    first: int
    second: tuple[int, int]
    forecasts: tuple[Fraction, ...]


@dataclass(frozen=True)
class _Event:
    evidence: tuple[tuple[int, int], ...]
    forecast: Fraction


@dataclass(frozen=True)
class _Frame:
    prior: Fraction
    plans: tuple[tuple[_Event, ...], ...]


def _rows(data: bytes, width: int) -> list[list[str]]:
    if not data.endswith(b"\n"):
        raise ValueError("Expected LF-terminated TSV records")
    rows = [line.split("\t") for line in data[:-1].decode("ascii").split("\n")]
    if any(len(row) != width for row in rows):
        raise ValueError("Wrong number of TSV fields")
    return rows


def _integer(token: str) -> int:
    result = int(token)
    if str(result) != token:
        raise ValueError("Expected canonical integer")
    return result


def _probability(token: str) -> Fraction:
    if len(token) > 40 or not all(c in "0123456789/" for c in token):
        raise ValueError("Expected a bounded rational")
    try:
        result = Fraction(token)
    except ZeroDivisionError as exc:
        raise ValueError("Invalid denominator") from exc
    if not 0 <= result <= 1 or str(result) != token:
        raise ValueError("Expected a canonical probability")
    return result


def _policy(fields: list[str], *, fixed: bool) -> tuple[_Event, ...]:
    a, left, right = map(_integer, fields[:3])
    if any(q not in range(-1, 7) for q in (a, left, right)):
        raise ValueError("Unknown arc")
    if a == -1 and (left, right) != (-1, -1):
        raise ValueError("Inspection after stop")
    if a >= 0 and a in (left, right):
        raise ValueError("Repeated inspection")
    if fixed and left != right:
        raise ValueError(
            "Fixed inspection schedule depends on the first answer"
        )
    plan = _Plan(a, (left, right), tuple(map(_probability, fields[3:])))
    events: dict[tuple[tuple[int, int], ...], Fraction] = {}
    for slot, forecast in enumerate(plan.forecasts):
        first, second = divmod(slot, 2)
        evidence = tuple(
            (arc, answer)
            for arc, answer in (
                (plan.first, first),
                (plan.second[first], second),
            )
            if arc >= 0
        )
        if events.setdefault(evidence, forecast) != forecast:
            raise ValueError("Inconsistent duplicated forecast")
    return tuple(_Event(k, v) for k, v in events.items())


def _project(graph: int, x: int, y: int) -> int:
    z, w = sorted({0, 1, 2, 3} - {x, y})
    edges = ((x, y), (x, z), (z, y), (x, w), (w, y), (z, w), (w, z))
    return sum(
        ((graph >> (4 * a + b)) & 1) << i for i, (a, b) in enumerate(edges)
    )


def _label(world: int) -> int:
    # Search a path via the intermediate vertices reachable from x.
    if world & 1:
        return 1
    z = bool(world & 2)
    w = bool(world & 8)
    via_z = z or (w and bool(world & 64))
    via_w = w or (z and bool(world & 32))
    return int((via_z and bool(world & 4)) or (via_w and bool(world & 16)))


def _observed(paths: bytes) -> tuple[Population, int]:
    records: Population = Counter()
    seen: set[tuple[int, int, int]] = set()
    masks: dict[int, tuple[int, int]] = {}
    for row in _rows(paths, 12):
        idx, p, g, x, y, label, raw, fixed, adaptive, small, large, cost = map(
            _integer, row
        )
        if idx < 0 or (p | g) & ~0x7BDE or (x, y) not in _PAIRS:
            raise ValueError("Invalid set, mask or pair")
        if masks.setdefault(idx, (p, g)) != (p, g) or (idx, x, y) in seen:
            raise ValueError("Inconsistent or duplicate record")
        seen.add((idx, x, y))
        proposal, truth = _project(p, x, y), _project(g, x, y)
        if (label, raw) != (_label(truth), _label(proposal)):
            raise ValueError("Wrong reachability labels")
        if cost != (1 if truth & 1 else 3) or any(
            answer not in (-1, label)
            for answer in (fixed, adaptive, small, large)
        ):
            raise ValueError("Invalid noiseless record")
        records[proposal, truth] += 1
    if len(seen) != 12 * len(masks):
        raise ValueError("Incomplete ordered pair roster")
    return records, len(masks)


def _world_weight(proposal: int, truth: int) -> int:
    return 1 << (2 * (7 - (proposal ^ truth).bit_count()))


def _responses(event: _Event, truth: int) -> int:
    # Numerator in units of 1/25, integrating over unused responses.
    mass = (25, 5, 1)[len(event.evidence)]
    for arc, answer in event.evidence:
        if ((truth >> arc) & 1) == answer:
            mass *= 4
    return mass


def _verify(proposal: int, frame: _Frame) -> None:
    worlds = tuple((_world_weight(proposal, g), _label(g), g) for g in _WORLDS)
    for plan in frame.plans:
        total = 0
        for event in plan:
            mass = positive = 0
            for weight, label, truth in worlds:
                joint = weight * _responses(event, truth)
                mass += joint
                positive += joint * label
            if Fraction(positive, mass) != event.forecast:
                raise ValueError(
                    f"Incorrect nominal posterior for proposal {proposal}"
                )
            total += mass
        if total != 25 * 5**7:
            raise ArithmeticError("Response leaves do not partition the model")


def _parse(frames: bytes) -> list[_Frame]:
    rows = _rows(frames, 16)
    if len(rows) != len(_WORLDS):
        raise ValueError("Expected all 128 proposals")
    result: list[_Frame] = []
    for proposal, row in enumerate(rows):
        if _integer(row[0]) != proposal:
            raise ValueError("Frames must follow proposal order")
        prior = _probability(row[1])
        frame = _Frame(
            prior,
            (
                (_Event((), prior),),
                _policy(row[2:9], fixed=False),
                _policy(row[9:], fixed=True),
            ),
        )
        _verify(proposal, frame)
        result.append(frame)
    return result


def _decision(p: Fraction, label: int) -> str:
    if p * 4 > 3:
        return "correct" if label else "error"
    if p * 4 < 1:
        return "error" if label else "correct"
    return "abstain"


def _metrics(events: Events, denominator: int) -> dict[str, object]:
    if events.total() != denominator:
        raise ArithmeticError("Response mass mismatch")
    counts: Counter[str] = Counter()
    brier = Fraction()
    gaps = [Fraction() for _ in range(10)]
    bins = [0] * 10
    for (prior, posterior, inspections, label), mass in events.items():
        before = _decision(prior, label)
        after = _decision(posterior, label)
        counts[after] += mass
        counts[before + "_to_" + after] += mass
        counts["inspections"] += mass * inspections
        error = posterior - label
        brier += 2 * error * error * mass
        index = min(9, (posterior * 10).__floor__())
        gaps[index] += mass * error
        bins[index] += mass
    cost = Fraction(counts["inspections"], 100 * denominator)
    loss = Fraction(4 * counts["error"] + counts["abstain"], 4 * denominator)
    rates = {
        key: str(Fraction(counts[key], denominator))
        for key in (
            "correct",
            "error",
            "abstain",
            "inspections",
            "error_to_correct",
            "correct_to_error",
            "correct_to_abstain",
            "abstain_to_correct",
            "abstain_to_error",
            "error_to_abstain",
        )
    }
    return {
        **rates,
        "coverage": str(1 - Fraction(counts["abstain"], denominator)),
        "cost": str(cost),
        "brier": str(brier / denominator),
        "brier_with_cost": str(brier / denominator + cost),
        "decision_loss": str(loss),
        "decision_loss_with_cost": str(loss + cost),
        "ece": str(sum(map(abs, gaps), Fraction()) / denominator),
        "bin_mass": [str(Fraction(b, denominator)) for b in bins],
        "bin_signed_gap_mass": [str(g / denominator) for g in gaps],
    }


def _report(
    population: Population, frames: list[_Frame], sets: int | None
) -> dict[str, object]:
    nominal: dict[str, object] = {}
    stress: dict[str, object] = {}
    total = population.total()
    for branch, name in enumerate(_BRANCHES):
        normal: Events = Counter()
        fair: Events = Counter()
        for (proposal, truth), weight in population.items():
            frame = frames[proposal]
            label = _label(truth)
            for event in frame.plans[branch]:
                length = len(event.evidence)
                key = frame.prior, event.forecast, length, label
                normal[key] += weight * _responses(event, truth)
                fair[key] += weight * (4 >> length)
        nominal[name] = _metrics(normal, total * 25)
        stress[name] = _metrics(fair, total * 4)
    return {
        "sets": sets,
        "questions": total if sets is not None else len(population),
        "distinct_mask_pairs": len(population),
        "weight_sum": total,
        "nominal": nominal,
        "stress": stress,
    }


def score(frames: bytes, paths: bytes) -> bytes:
    """Verify nominal posteriors and return exact JSON risks per question.

    Args:
        frames: LF-terminated ordered proposal TSV with 128 rows of 16 fields.
        paths: LF-terminated anonymous path TSV with twelve pairs per valid set.

    Returns:
        UTF-8 JSON with canonical rational strings. Observed questions have
        equal weight. Synthetic questions enumerate proposal and world pairs
        with integer weights normalized by weight_sum. Stress retains nominal
        forecasts with independent fair answers. Transitions start at the prior.
        Positive signed bin gaps mean overprediction, weighted by bin mass.

    Raises:
        ValueError: Invalid framing, policy, posterior or path records.
        ArithmeticError: An internal probability conservation check failed.
    """
    policies = _parse(frames)
    observed, sets = _observed(paths)
    model: Population = Counter(
        {(p, g): _world_weight(p, g) for p in _WORLDS for g in _WORLDS}
    )
    result = {
        "observed": _report(observed, policies, sets),
        "synthetic": _report(model, policies, None),
    }
    return (
        json.dumps(result, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode()
