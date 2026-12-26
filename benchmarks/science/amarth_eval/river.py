"""Anonymous regular-window protocol and private lag-to-summary projection."""

from datetime import datetime, timedelta
from hashlib import sha256

from science.river_eval import Series
from science.river_eval.inputs import Matrix


def check_pin(payload: bytes, expected: str) -> None:
    """Fail closed on any changed observation, order or declared control."""
    if sha256(payload).hexdigest() != expected:
        raise ValueError("Frozen river digest mismatch")


def encode(series: Series) -> bytes:
    """Keep regular complete station measurements, omitting selection metadata."""
    if not 32 <= len(series.values) <= 512:
        raise ValueError("Unexpected sample count")
    prior = None
    output = bytearray()
    for stamp, row in zip(series.timestamps, series.values, strict=True):
        point = datetime.fromisoformat(stamp)
        if prior is not None and point - prior != timedelta(hours=6):
            raise ValueError("Not a six-hour panel")
        if len(row) != 3 or None in row:
            raise ValueError("Incomplete station panel")
        output.extend((" ".join(map(str, row)) + "\n").encode("ascii"))
        prior = point
    return bytes(output)


def decode(payload: bytes) -> Matrix:
    """Collapse all supported lags in effect-by-cause order, excluding self-history."""
    if len(payload) > 1024:
        raise ValueError("Oversized history")
    seen: set[tuple[int, int, int]] = set()
    matrix = [[0.0] * 3 for _ in range(3)]
    for line in payload.splitlines():
        source, target, lag = map(int, line.split())
        triple = (source, target, lag)
        if triple in seen or not all(1 <= n <= 3 for n in triple):
            raise ValueError("Invalid temporal coordinate")
        seen.add(triple)
        if source != target:
            matrix[target - 1][source - 1] = 1.0
    return tuple(tuple(row) for row in matrix)
