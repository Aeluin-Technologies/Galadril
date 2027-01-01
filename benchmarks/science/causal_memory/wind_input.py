"""Verify the frozen wind release and project only assigned flags and sensors."""

import csv
import math
from array import array
from collections.abc import Iterator
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import BytesIO, StringIO
from zipfile import ZipFile

from science.causal_memory.wind_prior import SENSORS

_ROOT = "wt_validate_v1/"
_RELEASE = "7dcb885b1bf69ae0a15a3652fec9707234d5b06a57a37d924a3c9839bb745c72"

type Row = tuple[int, tuple[float, ...]]


@dataclass(frozen=True, slots=True, repr=False)
class Experiment:
    """One intervention source with original row order and no target hints."""

    source: str
    rows: tuple[Row, ...]


@dataclass(frozen=True, slots=True)
class Design:
    """Public source, file suffix, waiting time, sample count and two levels."""

    source: str
    suffix: str
    wait: int
    count: int
    low: float
    high: float
    readback: bool = False

    @property
    def stem(self) -> str:
        """Return the exact member stem, including an optional target suffix."""
        return (
            "validate_"
            + self.source
            + ("_" + self.suffix if self.suffix else "")
        )

    @property
    def key(self) -> str:
        """Derive the stable experimental index without an explicit target."""
        return sha256(("wind-v1/" + self.stem).encode("ascii")).hexdigest()


_DESIGNS = (
    Design("hatch", "mic", 0, 4000, 0, 45),
    Design("hatch", "rpms", 10000, 200, 0, 45),
    Design("hatch", "pressures", 0, 50, 0, 45),
    Design("pot_1", "", 0, 200, 0, 255),
    Design("pot_2", "", 0, 200, 0, 255),
    Design("osr_1", "", 0, 500, 1, 8),
    Design("osr_2", "", 0, 500, 1, 8),
    Design("osr_mic", "", 0, 500, 1, 8),
    Design("osr_in", "", 0, 1000, 1, 8),
    Design("osr_out", "", 0, 1000, 1, 8),
    Design("osr_upwind", "", 0, 200, 1, 8),
    Design("osr_downwind", "", 0, 200, 1, 8),
    Design("osr_ambient", "", 0, 8000, 1, 8),
    Design("osr_intake", "", 0, 200, 1, 8),
    Design("v_1", "", 0, 200, 1.1, 5),
    Design("v_2", "", 0, 200, 1.1, 5),
    Design("v_mic", "", 0, 200, 1.1, 5),
    Design("v_in", "", 0, 200, 1.1, 5),
    Design("v_out", "", 0, 200, 1.1, 5),
    Design("load_in", "", 10000, 50, 0.01, 1),
    Design("load_in", "mic", 10000, 200, 0.01, 1),
    Design("load_out", "", 10000, 50, 0.01, 1),
    Design("load_out", "mic", 10000, 200, 0.01, 1),
    Design("res_in", "", 0, 1000, 0, 1),
    Design("res_out", "", 0, 1000, 0, 1),
    Design("load_in", "current_out", 5000, 100, 0.01, 1),
    Design("load_out", "current_in", 5000, 100, 0.01, 1),
    Design("load_out", "pressure_intake", 8000, 3000, 0.01, 1),
)


def _number(field: str) -> float:
    if not field.isascii() or "_" in field or field.strip() != field:
        raise ValueError("Invalid number")
    value = float(field)
    if not math.isfinite(value):
        raise ValueError("Nonfinite number")
    return value


_FIELDS = frozenset(
    ("timestamp", "config", "counter", "flag", "intervention", *SENSORS)
) | {design.source for design in _DESIGNS}


def _assignment(fields: dict[str, str], design: Design) -> tuple[int, float]:
    flag = _number(fields["flag"])
    if flag not in (0.0, 1.0) or Decimal(fields["flag"]) != int(flag):
        raise ValueError("Invalid assignment")
    assigned = design.low if flag == 0 else design.high
    return int(flag), assigned


def _single(level: str, intended: float) -> bool:
    value = _number(level)
    if Decimal(level) == Decimal(str(intended)):
        return False
    rounded = array("f", [intended])
    if (
        rounded.itemsize != 4
        or value != rounded[0]
        or Decimal(level) != Decimal(str(rounded[0]))
    ):
        raise ValueError("Unsupported actuator encoding")
    return True


def inspect_levels(raw: bytes, design: Design) -> tuple[int, int]:
    """Count rows and exact single-precision encodings without reading outcomes.

    This audit does not release rows to a policy or waive the design count.
    Accept canonical numeric readback only. Never infer an actuator tolerance.
    """
    reader = csv.reader(StringIO(raw.decode("utf-8"), newline=""), strict=True)
    header = next(reader, list[str]())
    if len(header) != len(set(header)) or not {"flag", design.source}.issubset(
        header
    ):
        raise ValueError("Invalid assignment header")
    count = encoded = 0
    for row in reader:
        fields = dict(zip(header, row, strict=True))
        _, intended = _assignment(fields, design)
        encoded += int(_single(fields[design.source], intended))
        count += 1
    return count, encoded


def _row(fields: dict[str, str], design: Design) -> Row:
    flag, assigned = _assignment(fields, design)
    level = fields[design.source]
    if design.readback:
        _ = _single(level, assigned)
    elif _number(level) != assigned or Decimal(level) != Decimal(str(assigned)):
        raise ValueError("Assignment mismatch")
    return int(flag), tuple(_number(fields[name]) for name in SENSORS)


def decode(raw: bytes, design: Design) -> Experiment:
    """Check the exact column set and every assignment before returning rows.

    Raises:
        ValueError: Invalid schema, count, assignment or sensor reading.
    """
    try:
        reader = csv.reader(
            StringIO(raw.decode("utf-8"), newline=""), strict=True
        )
        header = next(reader, list[str]())
        if len(header) != len(_FIELDS) or frozenset(header) != _FIELDS:
            raise ValueError("Invalid header")
        rows = tuple(
            _row(dict(zip(header, values, strict=True)), design)
            for values in reader
        )
        if len(rows) != design.count:
            raise ValueError("Invalid number of assignments")
    except (csv.Error, ValueError, InvalidOperation):
        raise ValueError("Invalid wind experiment") from None
    return Experiment(design.source, rows)


def inventory(archive: bytes) -> Iterator[tuple[Design, bytes]]:
    """Verify identity, member inventory and expanded size before projection.

    Raises:
        ValueError: Any deviation from the frozen release or experiment contract.
    """
    if len(archive) != 890_221 or sha256(archive).hexdigest() != _RELEASE:
        raise ValueError("Invalid wind release")
    members = {_ROOT + design.stem + ".csv": design for design in _DESIGNS}
    with ZipFile(BytesIO(archive)) as bundle:
        infos = bundle.infolist()
        if (
            len(members) != 28
            or len(infos) != 29
            or set(bundle.namelist()) != {_ROOT, *members}
            or bundle.getinfo(_ROOT).file_size != 0
            or sum(info.file_size for info in infos) != 6_672_524
        ):
            raise ValueError("Invalid wind inventory")
        for name, design in members.items():
            yield design, bundle.read(name)


def load(archive: bytes) -> dict[str, Experiment]:
    """Admit only the exact original design, including every required row."""
    return {
        design.key: decode(raw, design) for design, raw in inventory(archive)
    }


def observed_design(design: Design) -> Design:
    """Represent the readback levels and the only known gap for WIND-49."""
    count = 49 if design.stem == "validate_load_out" else design.count
    return replace(design, readback=True, count=count)


def load_observed(archive: bytes) -> dict[str, Experiment]:
    """Require the exact documented release, including its known deviations."""
    observations: dict[str, Experiment] = {}
    total = encoded = affected = 0
    for design, raw in inventory(archive):
        count, single = inspect_levels(raw, design)
        total += count
        encoded += single
        affected += int(single > 0)
        observations[design.key] = decode(raw, observed_design(design))
    if (total, encoded, affected) != (23449, 2343, 12):
        raise ValueError("Source differs from WIND-49")
    return observations
