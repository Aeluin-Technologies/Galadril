"""One world per booking. Three disjoint comparisons observe that same world."""

from dataclasses import dataclass
from hashlib import sha256
from random import Random

from science.registers.cohorts import (
    ENVIRONMENTS,
    SUBJECTS,
    Comparison,
    Truth,
    comparison_fields,
    development,
    tape,
)

PROFILES = ("stable", "direct_damage", "bridge_damage")
STATES = ("000", "001", "010", "011", "012")
EDGES = ((0, 1), (0, 2), (1, 2))


def identity(assigned: int, token: int) -> str:
    """Copy one existing identity or introduce a fresh external person."""
    if assigned not in (0, 1) or token not in (0, 1, 2):
        raise ValueError("Invalid booking")
    if assigned:
        return "001" if token == 2 else "000"
    return "01" + str(token)


@dataclass(frozen=True, slots=True)
class Booking:
    """Measurements only, in fixed endpoint order."""

    direct: Comparison
    index_bridge: Comparison
    receipt_bridge: Comparison

    def pairs(self) -> tuple[Comparison, Comparison, Comparison]:
        """Preserve the 01, 02, 12 order through inference and replay."""
        return self.direct, self.index_bridge, self.receipt_bridge

    def fields(self) -> tuple[int, ...]:
        """Blind all inputs except the nine permitted agreement bits."""
        return tuple(v for pair in self.pairs() for v in pair.fields())

    def pin(self) -> str:
        """Bind three fixed-width roots independently of any response."""
        body = b"".join(bytes.fromhex(r.pin()) for r in self.pairs())
        return sha256(b"triad-v1" + body).hexdigest()


@dataclass(frozen=True, slots=True)
class Panel:
    """Private fixture, never passed to a provider."""

    rows: tuple[Booking, ...]
    truth: tuple[Truth, ...]
    states: tuple[str, ...]


def training_panel() -> tuple[list[tuple[int, ...]], list[int]]:
    """Extend the original training panel using one common auxiliary identity."""
    direct, labels = development()
    prefix = ("triad-v1", "train")
    tokens = Random(tape(*prefix, "token"))
    left = Random(tape(*prefix, "02"))
    right = Random(tape(*prefix, "12"))
    x: list[tuple[int, ...]] = []
    for features, z in zip(direct, labels, strict=True):
        i, r, w = identity(z, tokens.randrange(3))
        first = comparison_fields(left, int(i == w), 0.2, "")
        second = comparison_fields(right, int(r == w), 0.2, "")
        x.append(features + first.fields() + second.fields())
    return x, labels


def booking_panel(
    profile: str, environment: int, *, response_tape: str = "response"
) -> Panel:
    """Generate an independent cohort, allowing response-only falsification."""
    if profile not in PROFILES or not 0 <= environment < ENVIRONMENTS:
        raise ValueError("Unsupported triad panel")
    prefix = ("triad-v1", "evaluation", profile, str(environment))
    allocate = Random(tape(*prefix, "allocation"))
    tokens = Random(tape(*prefix, "token"))
    noise = Random(tape(*prefix, "outcome", response_tape))
    direct = 0.65 if profile == "direct_damage" else 0.2
    other = 0.65 if profile == "bridge_damage" else 0.2
    rows: list[tuple[Booking, Truth, str]] = []
    for index in range(SUBJECTS):
        z = allocate.randrange(2)
        world = identity(z, tokens.randrange(3))
        records: list[Comparison] = []
        for (i, j), damage in zip(EDGES, (direct, other, other), strict=True):
            role = (*prefix, str(index), str(i), str(j))
            records.append(
                comparison_fields(
                    Random(tape(*role, "features")),
                    int(world[i] == world[j]),
                    damage,
                    tape(*role, "alias").hex(),
                )
            )
        a, b, c = records
        row = Booking(a, b, c)
        p, q, em, er, ey = (noise.gauss(0, 1) for _ in range(5))
        rows.append(
            (row, Truth(row.pin(), z, (p + q + em + er) / 4 + ey), world)
        )
    Random(tape(*prefix, "order")).shuffle(rows)
    return Panel(
        tuple(r for r, _, _ in rows),
        tuple(t for _, t, _ in rows),
        tuple(w for _, _, w in rows),
    )
