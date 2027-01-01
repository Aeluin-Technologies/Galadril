"""Record actual source times before asynchronous admission to the Gateway."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Measurement:
    """Immutable bytes and evidence retained before the first transfer."""

    utc_ms: int
    content: bytes
    digest: str


def _utc_ms() -> int:
    return time.time_ns() // 1_000_000


def measure(value: bytes, now_ms: Callable[[], int] = _utc_ms) -> Measurement:
    """Envelope one sampled value with its actual Unix time in milliseconds."""
    stamp = now_ms()
    content = json.dumps(
        {"timestamp": stamp, "content": value.decode(), "encoding": "utf-8"},
        separators=(",", ":"),
    ).encode()
    return Measurement(stamp, content, hashlib.sha256(content).hexdigest())


async def capture(
    count: int,
    observe: Callable[[int], bytes],
    *,
    now_ms: Callable[[], int] = _utc_ms,
    monotonic: Callable[[], float] = time.monotonic,
    wait: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> tuple[Measurement, ...]:
    """Sample at one-second deadlines, away from UTC bucket boundaries.

    Raises:
        ValueError: If outside the fixture budget or the observed sequence
            skips, duplicates or reverses a second. Never retry a sample.
    """
    if not 1 <= count <= 36:
        raise ValueError("Source measurement count outside fixture budget")
    deadline = monotonic() + (1500 - now_ms() % 1000) / 1000
    captured: list[Measurement] = []
    for index in range(count):
        await wait(max(0.0, deadline - monotonic()))
        sample = measure(observe(index), now_ms)
        if (
            captured
            and sample.utc_ms // 1000 != captured[-1].utc_ms // 1000 + 1
        ):
            raise ValueError(
                "Source measurements occupy nonconsecutive seconds"
            )
        captured.append(sample)
        deadline += 1.0
    return tuple(captured)
