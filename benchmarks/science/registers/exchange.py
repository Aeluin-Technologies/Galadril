"""One-way reader of bounded synthetic LI projections from a trusted process."""

import re
import struct
import subprocess
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from science.files import regular_reader
from science.registers.decisions import validate_order
from science.registers.provider import Score

_MAX_BLOCK = 65_536
_MAX_HEADER = 512
_MAX_BATCH = 240


def prefix_for(score: Score) -> bytes:
    """Preserve the bits of the fitted score across the scalar transport."""
    bits = int.from_bytes(struct.pack(">d", score.probability), "big")
    return f"{score.pin}\t{score.model}\t{bits}\t{score.seed}".encode("ascii")


@dataclass(frozen=True, slots=True)
class Evidence:
    """One summary from Rust, tied to the archived exchange in input order."""

    revision: str
    wire_sha256: str
    draws: str
    conditional: float

    @property
    def frequency(self) -> float:
        """Frequency in the retained worlds, without any calibration claim."""
        return self.draws.count("1") / len(self.draws)


@dataclass(frozen=True, slots=True)
class Batch:
    """The host retains full synthetic archives and process costs."""

    evidence: tuple[Evidence, ...]
    wire: bytes
    elapsed_ns: int


def _roster(scores: tuple[Score, ...]) -> None:
    if (
        not 1 <= len(scores) <= _MAX_BATCH
        or len({s.model for s in scores}) != 1
    ):
        raise ValueError("Invalid batch")
    pins = tuple(s.pin for s in scores)
    validate_order(pins, pins)
    if len({s.seed for s in scores}) != len(scores):
        raise ValueError("Reused sampler stream")


def decode(scores: tuple[Score, ...], wire: bytes) -> tuple[Evidence, ...]:
    """Reject incomplete batches. The Rust peer verifies the LI/GOL proof."""
    _roster(scores)
    source = BytesIO(wire)
    results: list[Evidence] = []
    for score in scores:
        line = source.readline(_MAX_HEADER + 1)
        if len(line) > _MAX_HEADER or not line.endswith(b"\n"):
            raise ValueError("Missing or oversized header")
        prefix = prefix_for(score) + b"\t"
        if not line.startswith(prefix):
            raise ValueError("Foreign prediction")
        revision, draws, size, conditional = line[len(prefix) : -1].split(b"\t")
        if (
            not re.fullmatch(rb"[0-9a-f]{64}", revision)
            or not re.fullmatch(rb"[01]{128}", draws)
            or not re.fullmatch(rb"[1-9][0-9]{0,4}", size)
            or int(size) > _MAX_BLOCK
            or not isclose(
                float(conditional), score.probability, rel_tol=0, abs_tol=1e-10
            )
        ):
            raise ValueError("Invalid LI summary")
        sealed = source.read(int(size))
        if len(sealed) != int(size):
            raise ValueError("Truncated LI archive")
        results.append(
            Evidence(
                revision.decode("ascii"),
                sha256(sealed).hexdigest(),
                draws.decode("ascii"),
                float(conditional),
            )
        )
    if source.read(1):
        raise ValueError("Trailing evidence")
    return tuple(results)


def transfer(scores: tuple[Score, ...]) -> Batch:
    """Invoke only the pinned synthetic peer in a fresh private directory."""
    _roster(scores)
    request = b"".join(prefix_for(score) + b"\n" for score in scores)
    started = perf_counter_ns()
    wire = invoke(request, len(scores))
    return Batch(decode(scores, wire), wire, perf_counter_ns() - started)


def invoke(request: bytes, count: int) -> bytes:
    """Run the pinned peer. The caller must parse the entire framed result."""
    if not 1 <= count <= _MAX_BATCH or len(request) > 448 * count:
        raise ValueError("Invalid reader request")
    binary = Path.cwd() / "platform/amarth/tests/population/exchange"
    with TemporaryDirectory() as working:
        subprocess.run(
            [
                str(binary),
                "--exact",
                "support::register::booking_transfer",
                "--test-threads=1",
            ],
            cwd=working,
            input=request,
            env={"AMARTH_REGISTER_BATCH": "1"},
            timeout=300,
            check=True,
        )
        with regular_reader(Path(working) / "bookings.bin") as reader:
            return reader.read((_MAX_BLOCK + 1024) * count + 1)
