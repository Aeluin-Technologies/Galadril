"""Read the three-observation profile from a trusted, networkless LI/GOL peer."""

import re
import struct
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from itertools import batched
from math import fsum, isclose
from time import perf_counter_ns

from science.registers.cohorts import Comparison, tape
from science.registers.decisions import validate_order
from science.registers.exchange import invoke, prefix_for
from science.registers.provider import Provider, Score
from science.registers.triads import Booking

type Triple = tuple[float, float, float]

# Reference outputs of the two-record regression at ee1c6c89, in binary
# order 000..111. This is a rejection control, never a scoring provider.
_MODEL = "1eb4ad3d76d6dd0cb293e5d40f35cde919681a9ba2ea4207497a3fa521460956"
_REFERENCE = (
    0.010357048545708876,
    0.47049336148085696,
    0.36076410635958883,
    0.9795570783601855,
    0.21040614931686416,
    0.9576710894033148,
    0.9349385547911037,
    0.9991810446801976,
)


@dataclass(frozen=True, slots=True)
class Request:
    """One composite input, three distinct comparison roots, a shared model."""

    anchor: Score
    roots: tuple[str, str, str]
    second: float
    third: float

    def prefix(self) -> bytes:
        """Transmit all three pair predictions by exact binary64 bits."""
        extra = (
            str(int.from_bytes(struct.pack(">d", p), "big"))
            for p in (self.second, self.third)
        )
        return (
            b"T1\t"
            + prefix_for(self.anchor)
            + b"\t"
            + "\t".join((*extra, *self.roots)).encode("ascii")
        )

    def control(self) -> tuple[float, ...]:
        """Independent size-three algebra, used only to check LI's exhaustive law."""
        a, b, c = (
            p / (1 - p)
            for p in (self.anchor.probability, self.second, self.third)
        )
        weights = (2 * a * b * c, a, b, c, 1.0)
        return tuple(v / fsum(weights) for v in weights)


@dataclass(frozen=True, slots=True)
class Evidence:
    """Codes refer to STATES in the frozen protocol, with repetitions."""

    revision: str
    wire_sha256: str
    draws: str
    marginal: Triple
    exact: tuple[float, ...]

    def frequencies(self) -> Triple:
        """Derive all three event frequencies from whole states."""
        common = self.draws.count("0")
        a, b, c = ((common + self.draws.count(code)) / 128 for code in "123")
        return a, b, c


@dataclass(frozen=True, slots=True)
class Batch:
    """A complete sequence and its exact, replayable source bytes."""

    evidence: tuple[Evidence, ...]
    wire: bytes
    elapsed_ns: int


def _validate(items: tuple[Request, ...]) -> None:
    pins = tuple(v.anchor.pin for v in items)
    validate_order(pins, pins)
    roots = tuple(r for item in items for r in item.roots)
    if (
        len(set(roots)) != 3 * len(items)
        or len({v.anchor.model for v in items}) != 1
        or len({v.anchor.seed for v in items}) != len(items)
        or any(
            not 0 < p < 1
            for v in items
            for p in (v.anchor.probability, v.second, v.third)
        )
    ):
        raise ValueError("Invalid collection of booking requests")
    for item in items:
        body = b"".join(bytes.fromhex(r) for r in item.roots)
        if sha256(b"triad-v1" + body).hexdigest() != item.anchor.pin:
            raise ValueError("Substituted field bundle")


def _measurements(rows: tuple[Booking, ...]) -> tuple[Comparison, ...]:
    """Admit shared endpoints only with distinct observation bundles."""
    records = tuple(c for r in rows for c in r.pairs())
    for record in records:
        record.validate_measurement()
    aliases = tuple(c.alias for c in records)
    validate_order(aliases, aliases)
    return records


def requests(
    rows: tuple[Booking, ...], provider: Provider
) -> tuple[Request, ...]:
    """Score only the blinded fields. Each booking gets its own sampler tape."""
    records = _measurements(rows)
    scores = provider.predict(records)
    validate_order(
        tuple(r.pin() for r in records), tuple(s.pin for s in scores)
    )
    items: list[Request] = []
    for row, (a, b, c) in zip(
        rows, batched(scores, 3, strict=True), strict=True
    ):
        if not a.model == b.model == c.model:
            raise ValueError("Mixed comparison artifacts")
        pin = row.pin()
        seed = int.from_bytes(tape("triad-v1", "sampler", pin)[:8], "big")
        items.append(
            Request(
                Score(pin, a.model, a.probability, seed),
                (a.pin, b.pin, c.pin),
                b.probability,
                c.probability,
            )
        )
    _validate(tuple(items))
    return tuple(items)


def _read(item: Request, source: BytesIO) -> Evidence:
    prefix = item.prefix() + b"\t"
    header = source.readline(1025)
    if (
        not header.startswith(prefix)
        or len(header) > 1024
        or not header.endswith(b"\n")
    ):
        raise ValueError("Invalid triad header")
    revision, draws, length, p, q, r, *tail = header[len(prefix) : -1].split(
        b"\t"
    )
    marginal = (float(p), float(q), float(r))
    exact = tuple(map(float, tail))
    if (
        not re.fullmatch(rb"[0-9a-f]{64}", revision)
        or not re.fullmatch(rb"[0-4]{128}", draws)
        or not re.fullmatch(rb"[1-9][0-9]{0,4}", length)
        or int(length) > 65_536
        or not all(0 <= v <= 1 for v in (*marginal, *exact))
        or len(exact) != 5
        or any(
            not isclose(a, b, abs_tol=1e-12, rel_tol=0)
            for a, b in zip(exact, item.control(), strict=True)
        )
    ):
        raise ValueError("Invalid triad evidence")
    raw = source.read(int(length))
    if len(raw) != int(length):
        raise ValueError("Truncated transfer")
    return Evidence(
        revision.decode("ascii"),
        sha256(raw).hexdigest(),
        draws.decode("ascii"),
        marginal,
        exact,
    )


def decode(items: tuple[Request, ...], wire: bytes) -> tuple[Evidence, ...]:
    """Verify order, summary, analytical control and completeness of the stream."""
    _validate(items)
    source = BytesIO(wire)
    results = tuple(_read(item, source) for item in items)
    if source.read(1) or len({r.revision for r in results}) != len(results):
        raise ValueError("Unexpected or duplicate data")
    return results


def link(items: tuple[Request, ...], rows: tuple[Booking, ...]) -> Batch:
    """Reject substitutions against the frozen roster before any IPC."""
    _validate(items)
    _measurements(rows)
    for item, row in zip(items, rows, strict=True):
        seed = int.from_bytes(tape("triad-v1", "sampler", row.pin())[:8], "big")
        if (
            item.anchor.model != _MODEL
            or item.anchor.seed != seed
            or item.roots != tuple(pair.pin() for pair in row.pairs())
        ):
            raise ValueError("Unexpected booking, model or sampler tape")
        scores = (item.anchor.probability, item.second, item.third)
        for pair, score in zip(row.pairs(), scores, strict=True):
            high, middle, low = pair.fields()
            if score != _REFERENCE[4 * high + 2 * middle + low]:
                raise ValueError("Prediction differs from the frozen provider")
    data = b"".join(item.prefix() + b"\n" for item in items)
    started = perf_counter_ns()
    wire = invoke(data, len(items))
    return Batch(decode(items, wire), wire, perf_counter_ns() - started)
