"""Coordinate-only prediction. No access to station identifiers or graphs."""

import math
import sys
from hashlib import sha256

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

type Point = tuple[FiniteFloat, FiniteFloat]
type Matrix = tuple[tuple[FiniteFloat, ...], ...]


class _Frozen(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")


class Coordinates(_Frozen):
    """Two provider-independent lists in fixed private roster order."""

    east: tuple[Point, ...] = Field(min_length=3, max_length=700)
    flood: tuple[Point, ...] = Field(min_length=3, max_length=50)


class Frozen(_Frozen):
    """Predictions bound to one exact coordinate input."""

    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    identity: tuple[int, ...]
    east: Matrix
    flood: Matrix


def _scores(points: tuple[Point, ...]) -> Matrix:
    return tuple(
        tuple(
            1.0 / max(math.dist(a, b), 1e-8) if i != j else 0.0
            for j, b in enumerate(points)
        )
        for i, a in enumerate(points)
    )


def predict(coordinates: Coordinates) -> Frozen:
    """Assign the first exact-coordinate index and rank all pairs by proximity."""
    aliases: dict[Point, int] = {}
    names = tuple(
        aliases.setdefault(point, i)
        for i, point in enumerate(coordinates.east + coordinates.flood)
    )
    return Frozen(
        sha256=sha256(coordinates.model_dump_json().encode()).hexdigest(),
        identity=names,
        east=_scores(coordinates.east),
        flood=_scores(coordinates.flood),
    )


if __name__ == "__main__":
    data = sys.stdin.buffer.read(65537)
    if len(data) > 65536:
        raise ValueError("Oversized roster")
    print(predict(Coordinates.model_validate_json(data)).model_dump_json())
