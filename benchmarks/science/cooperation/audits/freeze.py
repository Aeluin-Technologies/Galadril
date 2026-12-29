"""Rebind archived challenged forecasts to their exact blind projections."""

from dataclasses import dataclass
from hashlib import sha256
from math import exp, fsum
from pathlib import Path

from pydantic import TypeAdapter
from science.cooperation.audits.design import Vector
from science.cooperation.audits.pilot import Entry, Logistic
from science.cooperation.projection import Mandate, Projected, project
from science.registers.flat import Flat
from science.registers.triads import Booking

PILOT_SHA = "d4c108b2e5e25dbd2aabf7debb5fc798f14d8014a455e40cbb793e863fee0bdc"
_ROLES = b"0\t0\t1\t2\n1\t0\t1\t3\n"
_FRAME = TypeAdapter(Projected)


@dataclass(frozen=True, slots=True)
class Forecast:
    """Immutable pre-audit alternatives for one environment."""

    source: str
    challenged: bool
    agreements: int
    hgb: Vector
    exact: Vector
    replica: Vector

    def alternatives(self) -> dict[str, Vector]:
        """Apply the shared screen without changing the historical forecasts."""
        prior = (0.5,) * 24
        return {
            "prior": prior,
            "hgb": self.hgb,
            "li": self.exact,
            "replica": self.replica,
            "screen_hgb": prior if self.agreements < 25 else self.hgb,
            "screen_li": prior if self.agreements < 25 else self.exact,
        }


def _control(model: Logistic, row: Booking) -> float:
    def odds(fields: tuple[int, ...]) -> float:
        return exp(
            model.intercept[0]
            + fsum(w * x for w, x in zip(model.weights, fields, strict=True))
        )

    a, b, c = (odds(pair.fields()) for pair in row.pairs())
    common = 2 * a * b * c
    return (common + a) / fsum((common, a, b, c, 1.0))


def _align(
    frame: Projected, entry: Entry, model: Logistic, flat: Flat
) -> Forecast:
    left, right = frame.audits
    history = f"{left}\t{right}\t{entry.history}\n".encode()
    mandate = Mandate.verify(frame, _ROLES, history)
    rosters = project(frame, mandate)
    rows = rosters["challenge"]
    replica = tuple(_control(model, row) for row in rows)
    if (
        sha256(_FRAME.dump_json(frame)).hexdigest() != entry.source
        or entry.mandate != sha256(_ROLES).hexdigest()
        or entry.challenged != (rows != rosters["AGE"])
        or entry.hgb != tuple(flat.predict(row)[1] for row in rows)
        or not all(
            abs(p - q) <= 1e-12
            for p, q in zip(entry.exact, replica, strict=True)
        )
    ):
        raise ValueError("Challenged score replay failed")
    return Forecast(
        entry.source,
        entry.challenged,
        sum(sum(r.fields()) for r in rows),
        entry.hgb,
        entry.exact,
        replica,
    )


def freeze(frames: tuple[Projected, ...], raw: bytes) -> tuple[Forecast, ...]:
    """Reject altered, reordered or incomplete exposures before sampling."""
    if sha256(raw).hexdigest() != PILOT_SHA or len(frames) != 100:
        raise ValueError("Unregistered development pilot")
    logistic, hgb, *rows = raw.splitlines()
    model = TypeAdapter(Logistic).validate_json(logistic, strict=True)
    flat = TypeAdapter(Flat).validate_json(hgb, strict=True)
    decoder = TypeAdapter(Entry)
    return tuple(
        _align(frame, decoder.validate_json(row, strict=True), model, flat)
        for frame, row in zip(frames, rows, strict=True)
    )


def fixture() -> bytes:
    """Read the fixed-size runfile from this trusted test package."""
    with Path(__file__).with_name("pilot.jsonl").open("rb") as stream:
        return stream.read(133685)
