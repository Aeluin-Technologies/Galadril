"""Independent synthetic bookings, with disjoint allocation and outcome tapes."""

import hmac
import re
from dataclasses import dataclass
from hashlib import sha256
from random import Random

_KEY = b"split-registers-development-v1"
_ALPHABET = (8, 16, 32)
SUBJECTS = 24
ENVIRONMENTS = 100
PROFILES = ("stable", "damaged")


def tape(*names: str) -> bytes:
    """Frame each development stream independently of call and arm order."""
    parts = [s.encode("ascii") for s in ("development", *names)]
    return hmac.digest(
        _KEY, b"".join(len(p).to_bytes(4, "big") + p for p in parts), "sha256"
    )


@dataclass(frozen=True, slots=True)
class Comparison:
    """The entire allowed view for the structured pair scorer."""

    alias: str
    intake: tuple[int, ...]
    receipt: tuple[int, ...]

    def validate_measurement(self) -> None:
        """Require one opaque observation and the registered categorical domains."""
        if not re.fullmatch(r"[a-f0-9]{64}", self.alias):
            raise ValueError("Invalid observation alias")
        for record in (self.intake, self.receipt):
            for value, size in zip(record, _ALPHABET, strict=True):
                if type(value) is not int or not 0 <= value < size:
                    raise ValueError("Invalid categorical observation")

    def fields(self) -> tuple[int, ...]:
        """One comparison per field, including accidental agreement."""
        return tuple(
            int(a == b) for a, b in zip(self.intake, self.receipt, strict=True)
        )

    def pin(self) -> str:
        """Commit both records in fixed role order under their booking alias."""
        return sha256(
            bytes.fromhex(self.alias) + bytes(self.intake + self.receipt)
        ).hexdigest()


@dataclass(frozen=True, slots=True)
class Truth:
    """Private grading record. Only the factual readout reaches estimation."""

    pin: str
    assigned: int
    baseline: float

    @property
    def response(self) -> float:
        """Realized outcome with unit effect and shared disturbance."""
        return self.baseline + self.assigned


def comparison_fields(
    rng: Random, active: int, damage: float, alias: str
) -> Comparison:
    """Measure one relationship on a fresh and disjoint feature bundle."""
    index = tuple(rng.randrange(k) for k in _ALPHABET)
    other = tuple(rng.randrange(k) for k in _ALPHABET)
    receipt = tuple(
        rng.randrange(k) if rng.random() < damage else value
        for k, value in zip(_ALPHABET, index if active else other, strict=True)
    )
    return Comparison(alias, index, receipt)


def development() -> tuple[list[tuple[int, ...]], list[int]]:
    """Balanced supervised development set, with no evaluation subjects."""
    rng = Random(tape("training"))
    labels = [0, 1] * 4096
    rng.shuffle(labels)
    return (
        [comparison_fields(rng, z, 0.2, "").fields() for z in labels],
        labels,
    )


def cohort(
    profile: str, environment: int
) -> tuple[tuple[Comparison, ...], tuple[Truth, ...]]:
    """Shuffle the two aligned rosters before separating their visibility."""
    if profile not in PROFILES or not 0 <= environment < ENVIRONMENTS:
        raise ValueError("Unregistered population")
    prefix = ("evaluation", profile, str(environment))
    allocate = Random(tape(*prefix, "coin"))
    source = Random(tape(*prefix, "fields"))
    noise = Random(tape(*prefix, "response"))
    damage = 0.2 if profile == "stable" else 0.65
    rows: list[tuple[Comparison, Truth]] = []
    for i in range(SUBJECTS):
        alias = tape(*prefix, "alias", str(i)).hex()
        z = allocate.randrange(2)
        p, q, em, er, ey = (noise.gauss(0, 1) for _ in range(5))
        readout = p + q + em + er
        comparison = comparison_fields(source, z, damage, alias)
        rows.append((comparison, Truth(comparison.pin(), z, readout / 4 + ey)))
    Random(tape(*prefix, "order")).shuffle(rows)
    return tuple(r for r, _ in rows), tuple(t for _, t in rows)
