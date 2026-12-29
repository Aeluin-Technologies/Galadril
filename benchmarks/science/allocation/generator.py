"""Independent, outcome-blind synthetic register generation for the custodian."""

import hmac
from dataclasses import dataclass, field
from math import tanh
from random import Random

from science.allocation.grading import (
    Trial,
    Truth,
    fingerprint,
    grade,
    oracle_contrast,
)
from science.allocation.panel import Baseline, Codes, Pair, Panel, Row

__all__ = [
    "Baseline",
    "Pair",
    "Panel",
    "Row",
    "Trial",
    "Truth",
    "development_intake",
    "fingerprint",
    "generate",
    "grade",
    "oracle_contrast",
]

_FAMILIES = {
    "development": "redraw",
    "validation": "slip",
    "test": "donor",
}
_PROFILES = ("stable", "stale", "comparable", "near_exact", "ambiguous")


@dataclass(frozen=True, slots=True)
class _Tapes:
    key: bytes = field(repr=False)
    split: str
    index: int

    def digest(self, *stream: str) -> bytes:
        names = (
            "split-allocation/v1",
            _FAMILIES[self.split],
            self.split,
            str(self.index),
            "0",
            *stream,
        )
        parts = (s.encode("ascii") for s in names)
        frame = b"".join(len(p).to_bytes(4, "big") + p for p in parts)
        return hmac.digest(self.key, frame, "sha256")

    def draw(self, *stream: str) -> Random:
        return Random(self.digest(*stream))


def _codes(rng: Random) -> Codes:
    return rng.randrange(8), rng.randrange(16), rng.randrange(32)


def _observe(raw: Codes, damage: float, family: str, rng: Random) -> Codes:
    if damage == 1.0:
        return _codes(rng)
    if family == "donor":
        return _codes(rng) if rng.random() < damage else raw

    def field_code(code: int, size: int) -> int:
        if rng.random() >= damage:
            return code
        if family == "slip":
            return (code + rng.choice((-1, 1))) % size
        return rng.randrange(size)

    cohort, region, birth = raw
    return field_code(cohort, 8), field_code(region, 16), field_code(birth, 32)


def _rates(profile: str, reverse: bool, *, past: bool) -> tuple[float, float]:
    if profile == "comparable":
        return 0.25, 0.25
    if profile == "near_exact":
        return 0.01, 0.01
    if profile == "ambiguous" and not past:
        return 1.0, 1.0
    if profile == "stale" and not past:
        reverse = not reverse
    return (0.55, 0.10) if reverse else (0.10, 0.55)


def _audit(tapes: _Tapes, source: int, damage: float) -> int:
    history = tapes.draw("verified", str(source))
    errors = tapes.draw("audit", str(source))
    incorrect = 0
    for _ in range(32):
        actual = _codes(history)
        measured = _observe(actual, damage, _FAMILIES[tapes.split], errors)
        incorrect += int(measured[2] != actual[2])
    return incorrect


def _booking(
    tapes: _Tapes,
    booking: str,
    layout: int,
    rates: tuple[float, float],
    recipient: int,
) -> tuple[Row, Row]:
    bridge = tapes.draw("bridge", booking).choice((0, recipient, 2))

    def compare(edge: str, left: int, right: int) -> tuple[Pair, Pair]:
        # Each edge has its own fields. Only alternative source readings
        # of the same edge reuse a latent bundle.
        latent = tapes.draw("latent", booking, edge)
        people = (_codes(latent), _codes(latent), _codes(latent))

        def record(source: str, damage: float) -> Pair:
            alias = tapes.digest("alias", booking, edge, source).hex()
            rng = tapes.draw("measurement", booking, edge, source)
            c, r, b = _observe(
                people[right], damage, _FAMILIES[tapes.split], rng
            )
            issue = rng.randrange(32)
            receipt = (c, r, issue, b) if layout else (c, r, b, issue)
            return Pair(alias, people[left], receipt)

        return record("a", rates[0]), record("b", rates[1])

    first, second = compare("01", 0, recipient)
    a, b = compare("02", 0, bridge)
    c, d = compare("12", recipient, bridge)
    return (first, a, c), (second, b, d)


def _baseline(tapes: _Tapes, booking: str, collider: str) -> Baseline:
    rng = tapes.draw("baseline", booking)
    p, q, em, er = (rng.gauss(0, 1) for _ in range(4))
    m = p + em + (q if collider == "M" else 0)
    r = m + er + (q if collider == "R" else 0)
    return p, q, m, r


def _outcomes(
    tapes: _Tapes, booking: str, collider: str, effect: float
) -> tuple[Baseline, tuple[float, float]]:
    p, q, m, r = _baseline(tapes, booking, collider)
    signal = r / 4
    if tapes.split == "validation":
        signal = abs(r) / 4
    elif tapes.split == "test":
        signal = tanh(r / 3)
    y0 = signal + tapes.draw("response", booking).gauss(0, 1)
    return (p, q, m, r), (y0, y0 + effect)


def generate(key: bytes, split: str, index: int) -> Trial:
    """Generate one disjoint 24-booking environment with one index per booking.

    Raises:
        ValueError: If the seed material or environment coordinate is invalid.
    """
    if not key or split not in _FAMILIES or type(index) is not int or index < 0:
        raise ValueError("Invalid split-allocation coordinates")
    tapes = _Tapes(key, split, index)
    profile = tapes.draw("quality").choice(_PROFILES)
    reverse = bool(tapes.draw("source").randrange(2))
    rates = _rates(profile, reverse, past=False)
    previous = _rates(profile, reverse, past=True)
    layout = tapes.draw("layout").randrange(2)
    collider = tapes.draw("collider").choice(("M", "R"))
    effect = tapes.draw("effect").choice((-1.0, 0.0, 1.0))

    order = list(range(24))
    tapes.draw("order").shuffle(order)
    recipients = tuple(
        tapes.draw("allocation", str(i)).randrange(2) for i in order
    )
    assignments = tuple(int(r == 0) for r in recipients)
    readings = tuple(
        _booking(tapes, str(i), layout, rates, recipient)
        for i, recipient in zip(order, recipients, strict=True)
    )
    outcomes = tuple(_outcomes(tapes, str(i), collider, effect) for i in order)
    potential = tuple(pair for _, pair in outcomes)
    panel = Panel(
        layout,
        (tuple(a for a, _ in readings), tuple(b for _, b in readings)),
        tuple(pair[z] for pair, z in zip(potential, assignments, strict=True)),
        (_audit(tapes, 0, previous[0]), _audit(tapes, 1, previous[1])),
        tuple(row for row, _ in outcomes),
    )
    return Trial(
        panel,
        Truth(
            assignments,
            effect,
            profile,
            recipients,
            potential,
            collider,
            fingerprint(panel),
        ),
    )


def development_intake(key: bytes, index: int) -> tuple[Baseline, ...]:
    """Provide an intake-only development control with 256 distinct subjects.

    The first 24 come from the trial. The remaining 232 have no trial
    assignments or outcomes. They share its structural equations and never
    enter the primary decision.
    """
    trial = generate(key, "development", index)
    tapes = _Tapes(key, "development", index)
    return trial.visible.baselines + tuple(
        _baseline(tapes, f"supplement-{i}", trial.truth.collider)
        for i in range(232)
    )
