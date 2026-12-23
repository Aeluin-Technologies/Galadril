"""Bounded JSONL worker for a single study partition in a fresh process."""

import json
import random
import sys
from contextlib import redirect_stdout
from dataclasses import asdict
from typing import Annotated, BinaryIO, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from science.contracts import Edge, Observation
from science.engine import discover, forecast, rank_causes

_LIMIT = 16 * 1024 * 1024
_INVALID = b'{"error":"invalid_case"}'


class _Wire(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", hide_input_in_errors=True
    )


class _Row(_Wire):
    index: int
    timestamp: str
    values: tuple[tuple[str, str], ...]

    def observation(self) -> Observation:
        return Observation(
            index=self.index, timestamp=self.timestamp, values=self.values
        )


class _Link(_Wire):
    source: str
    target: str
    lag: int


class _Request(_Wire):
    seed: int = Field(ge=0, le=4294967295)
    rows: tuple[_Row, ...] = Field(min_length=2, max_length=100000)


class _Discovery(_Request):
    task: Literal["discovery"]
    max_lag: int


class _Prediction(_Request):
    task: Literal["forecast"]
    channel: str
    horizon: int
    order: int


class _Diagnosis(_Request):
    incident: tuple[_Row, ...] = Field(min_length=2, max_length=100000)


class _Expert(_Diagnosis):
    task: Literal["expert"]
    edges: tuple[_Link, ...] = Field(max_length=1024)


class _Blind(_Diagnosis):
    task: Literal["autonomous"]
    max_lag: int


type Case = Annotated[
    _Discovery | _Prediction | _Expert | _Blind, Field(discriminator="task")
]
_CASE: TypeAdapter[Case] = TypeAdapter(Case)


def _encode(key: str, values: object) -> bytes:
    return json.dumps(
        {key: values}, allow_nan=False, separators=(",", ":")
    ).encode()


def predict(data: bytes) -> bytes:
    """Run a single seeded case without accepting paths or scoring metadata."""
    case = _CASE.validate_json(data)
    random.seed(case.seed)
    np.random.seed(case.seed)
    rows = tuple(row.observation() for row in case.rows)
    if isinstance(case, _Discovery):
        return _encode(
            "edges", [asdict(edge) for edge in discover(rows, case.max_lag)]
        )
    if isinstance(case, _Prediction):
        return _encode(
            "points",
            forecast(rows, case.channel, case.horizon, order=case.order),
        )
    incident = tuple(row.observation() for row in case.incident)
    if isinstance(case, _Expert):
        edges = tuple(
            Edge(source=e.source, target=e.target, lag=e.lag)
            for e in case.edges
        )
    else:
        edges = discover(rows, case.max_lag)
    return _encode("ranking", rank_causes(rows, incident, edges))


def serve(source: BinaryIO, destination: BinaryIO) -> int:
    """Emit one response per case. Oversized streams terminate with status 2."""
    for _ in range(128):
        line = source.readline(_LIMIT + 2)
        if not line:
            return 0
        if len(line.removesuffix(b"\n")) > _LIMIT:
            destination.write(_INVALID + b"\n")
            return 2
        try:
            with redirect_stdout(sys.stderr):
                result = predict(line)
        except (ValueError, ArithmeticError, np.linalg.LinAlgError):
            result = _INVALID
        destination.write(result + b"\n")
        destination.flush()
    return 2 if source.read(1) else 0


if __name__ == "__main__":
    raise SystemExit(serve(sys.stdin.buffer, sys.stdout.buffer))
