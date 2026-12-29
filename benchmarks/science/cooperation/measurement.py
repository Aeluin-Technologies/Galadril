"""From approved pre-outcome projections to alternate measurement assumptions."""

from collections.abc import Iterator
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from pydantic import TypeAdapter
from science.cooperation.linker import prepare
from science.cooperation.matched.calibration import Calibration, calibrate
from science.cooperation.measurement_gate import BASES, Pins, read_wire
from science.cooperation.projection import Projected
from science.cooperation.seal import Block
from science.registers.provider import train
from science.registers.triad_reader import Evidence, requests

type Vector = tuple[float, ...]
type _Records = dict[str, tuple[Evidence, ...]]
_HEADER = TypeAdapter(tuple[tuple[str, dict[str, str]], _Records])
_FRAME = TypeAdapter(Projected)


@dataclass(frozen=True, slots=True)
class Forecast:
    """One roster and its six outcome-blind measurement controls."""

    fields: tuple[tuple[int, ...], ...]
    hgb: Vector
    draws: Vector
    exact: Vector
    model: Calibration

    def scores(self, base: str) -> dict[str, Vector]:
        """Return the hard-decision inputs without altering the working law."""
        return {
            base + "_hgb": self.hgb,
            base + "_draws": self.draws,
            base + "_exact": self.exact,
            base + "_fixed": self.model.fixed,
            base + "_independent": self.model.independent,
            base + "_shared": self.model.scores,
        }


@dataclass(frozen=True, slots=True)
class Study:
    """Join all rosters to one projection and preserve the original order."""

    source: str
    frame: bytes
    forecasts: tuple[Forecast, ...]

    def scores(self) -> dict[str, Vector]:
        """Use all thirty selectors with no post-response selection."""
        return {
            k: v
            for base, forecast in zip(BASES, self.forecasts, strict=True)
            for k, v in forecast.scores(base).items()
        }


def reconstruct(
    home: Path, pins: Pins, blocks: tuple[Block, ...]
) -> Iterator[Study]:
    """Accept only the exact synthetic exchange of a previously exposed cohort.

    The caller owns the trusted directory and the output of the original
    blind worker. A digest check does not confer any new authority.

    Raises:
        ValueError: A pinned model, ordered field, receipt or transfer differs.
    """
    pins.verify_inputs(home)
    provider = train()
    if provider.artifact != (home / "model.json").read_bytes():
        raise ValueError("Unreproducible measurement surface")
    with (
        (home / "projected.jsonl").open("rb") as frames,
        (home / "receipts.jsonl").open("rb") as receipts,
        (home / "wires.bin").open("rb") as stream,
    ):
        for frame, receipt, block in zip(frames, receipts, blocks, strict=True):
            raw = frame.removesuffix(b"\n")
            point = _FRAME.validate_json(raw, strict=True)
            block.verify(sha256(raw).hexdigest())
            (source, digests), records = _HEADER.validate_json(
                receipt, strict=True
            )
            if block.refusals or source != block.source:
                raise ValueError("Missing or unrelated decisions")
            prepared = prepare(point)
            if (
                prepared.roles != block.mandate
                or prepared.mandate.receipt != block.history
                or set(digests) != {k + "L" for k in BASES}
                or records.keys() != digests.keys()
            ):
                raise ValueError("Substituted knowledge or forecast")
            forecasts: list[Forecast] = []
            for base in BASES:
                name = base + "L"
                roster = prepared.rosters[base]
                evidence = records[name]
                model = calibrate(
                    roster,
                    requests(roster, provider),
                    evidence,
                    read_wire(stream, digests[name]),
                )
                forecasts.append(
                    Forecast(
                        tuple(row.fields() for row in roster),
                        block.scores[base],
                        block.scores[name],
                        tuple(sum(e.exact[:2]) for e in evidence),
                        model,
                    )
                )
            yield Study(source, raw, tuple(forecasts))
        if stream.read(1):
            raise ValueError("Trailing LI transfer")
