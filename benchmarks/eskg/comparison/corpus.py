"""Read the GOL oracle and compare independently computed relation sets."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

COUNT = 80_000


@dataclass(frozen=True, slots=True)
class Frame:
    """One checked input, signed closure and all recursive groundings."""

    edge: int
    opposed: int
    reach: int
    refuted: int
    extensions: int


def read(stream: TextIO) -> list[Frame]:
    """Require the complete ordered corpus with bounded integer masks."""
    if stream.readline() != "seed,step,edge,opposed,reach,refuted,extensions\n":
        raise ValueError("Invalid corpus schema")
    frames: list[Frame] = []
    for index, row in enumerate(stream):
        seed, step, edge, opposed, reach, refuted, extensions = map(
            int, row.split(",")
        )
        if index >= COUNT or (seed, step - 1) != divmod(index, 8):
            raise ValueError("Unexpected history position")
        if not all(
            0 <= mask < 65536 for mask in (edge, opposed, reach, refuted)
        ):
            raise ValueError("Unexpected pair mask")
        if not 0 <= extensions < (1 << 64):
            raise ValueError("Unexpected grounding mask")
        frames.append(Frame(edge, opposed, reach, refuted, extensions))
    if len(frames) != COUNT:
        raise ValueError("Incomplete history corpus")
    return frames


def compare(
    oracle: Sequence[Frame], rows: TextIO, *, step: int | None = None
) -> None:
    """Require exact output and grounding sets plus explicit empty contexts."""
    actual = [[0] * 6 for _ in oracle]
    for line in rows:
        index, kind, value = map(int, line.split("\t"))
        if not 0 <= index < len(oracle) or not 0 <= kind < 6:
            raise ValueError("Invalid engine row")
        limit = (16, 16, 64, 16, 16, 1)[kind]
        if not 0 <= value < limit or actual[index][kind] & (1 << value):
            raise ValueError("Invalid or repeated engine member")
        actual[index][kind] |= 1 << value
    for index, frame in enumerate(oracle):
        expected = [
            frame.reach,
            frame.refuted,
            frame.extensions,
            frame.edge,
            frame.opposed,
            1,
        ]
        if actual[index] != expected:
            raise ValueError(
                f"Mismatch at seed {index if step else index // 8} step {step or index % 8 + 1}"
            )


def verify_digest(digest: str) -> None:
    """Refuse a new oracle version until a new explicit corpus freeze."""
    pin = (
        Path(__file__)
        .with_name("oracle.sha256")
        .read_text(encoding="ascii")
        .strip()
    )
    if digest != pin:
        raise ValueError("GOL corpus changed")
