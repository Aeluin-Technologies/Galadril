"""Score both authorized synthetic sources before any response is available."""

import re
from dataclasses import dataclass
from hashlib import sha256

from science.cooperation.linker import prepare
from science.cooperation.projection import Projected, Roster, challenged
from science.cooperation.verification.receipt import verify
from science.registers.cohorts import Comparison
from science.registers.flat import Flat
from science.registers.provider import Provider
from science.registers.triad_reader import link, requests
from science.registers.triads import Booking

type Vector = tuple[float, ...]


def _probabilities(values: Vector, size: int) -> bool:
    return (
        type(values) is tuple
        and len(values) == size
        and all(type(p) is float and 0 <= p <= 1 for p in values)
    )


def _pin(value: str) -> bool:
    return value != "0" * 64 and re.fullmatch("[0-9a-f]{64}", value) is not None


@dataclass(frozen=True, slots=True)
class Scores:
    """Five ordered 01 readouts for one source and one verified LI transfer.

    The conditional estimate integrates both endpoints' site updates. The
    exhaustive estimate sums the first two partition masses. The transfer
    clock covers the reader invocation and decode, excluding feature
    preparation and the second, independent receipt inspection.
    """

    flat: Vector
    limited: Vector
    draws: Vector
    conditional: Vector
    exact: Vector
    wire_sha256: str
    elapsed_ns: int

    def __post_init__(self) -> None:
        vectors = (
            self.flat,
            self.limited,
            self.draws,
            self.conditional,
            self.exact,
        )
        if (
            not all(_probabilities(v, 24) for v in vectors)
            or not _pin(self.wire_sha256)
            or type(self.elapsed_ns) is not int
            or self.elapsed_ns <= 0
        ):
            raise ValueError("Invalid source scores or transfer record")


@dataclass(frozen=True, slots=True)
class Scored:
    """Both source readouts, verified context pins and two source indices."""

    history: int
    challenge: int
    receipt: str
    roles: str
    left: Scores
    right: Scores

    def __post_init__(self) -> None:
        if (
            any(
                type(i) is not int or i not in (0, 1)
                for i in (self.history, self.challenge)
            )
            or not _pin(self.receipt)
            or not _pin(self.roles)
            or self.left.wire_sha256 == self.right.wire_sha256
        ):
            raise ValueError("Invalid source selection or repeated transfer")


def _aligned(data: Projected, source: int, column: int) -> Roster:
    rows: list[Booking] = []
    for row in data.sources[source]:
        direct, first, second = (
            Comparison(
                pair.alias,
                pair.intake,
                (*pair.receipt[:2], pair.receipt[column]),
            )
            for pair in row
        )
        rows.append(Booking(direct, first, second))
    return tuple(rows)


def _index(row: Booking) -> int:
    bits = row.fields()
    value = 0
    for i in (0, 1, 3, 4, 6, 7):
        value = 2 * value + bits[i]
    return value


def _source(
    rows: Roster, model: Provider, flat: Flat, restricted: Vector
) -> Scores:
    complete = tuple(flat.predict(row)[1] for row in rows)
    limited = tuple(restricted[_index(row)] for row in rows)
    items = requests(rows, model)
    batch = link(items, rows)
    records = batch.evidence
    verify(batch.wire, items, records)
    return Scores(
        complete,
        limited,
        tuple(r.frequencies()[0] for r in records),
        tuple(r.marginal[0] for r in records),
        tuple(sum(r.exact[:2]) for r in records),
        sha256(batch.wire).hexdigest(),
        batch.elapsed_ns,
    )


def score(
    data: Projected, model: Provider, flat: Flat, restricted: Vector
) -> Scored:
    """Apply one verified role map and one history read to both rosters.

    The trusted caller freezes the two tree surfaces before scoring. The
    restricted surface is indexed in lexicographic order by the first
    two agreement bits of edges 01, 02 and 12. All 24 bookings retain
    their input order. No individual audit label enters this operation.
    The link adapter checks each model prediction, seed and observation
    root. Receipt verification re-decodes the entire batch and checks
    every transferred world, score, checksum and exhaustive control.

    Raises:
        ValueError: A surface, context, transfer or score fails validation.
        OSError: A required peer or private staging area is unavailable.
        subprocess.SubprocessError: An external peer fails or times out.
    """
    if (
        not _probabilities(restricted, 64)
        or not _probabilities(flat.full, 512)
        or not _probabilities(flat.direct, 8)
    ):
        raise ValueError("Invalid comparison surface")
    prepared = prepare(data)
    column = prepared.mandate.birth
    rosters = (_aligned(data, 0, column), _aligned(data, 1, column))
    history = int(data.audits[1] < data.audits[0])
    switch = challenged(rosters[history], rosters[1 - history])
    challenge = 1 - history if switch else history
    if (
        rosters[0] != prepared.rosters["AG"]
        or rosters[history] != prepared.rosters["AGE"]
        or rosters[challenge] != prepared.rosters["challenge"]
    ):
        raise ValueError("Inconsistent role or source selection")
    return Scored(
        history,
        challenge,
        prepared.mandate.receipt,
        prepared.roles,
        _source(rosters[0], model, flat, restricted),
        _source(rosters[1], model, flat, restricted),
    )
