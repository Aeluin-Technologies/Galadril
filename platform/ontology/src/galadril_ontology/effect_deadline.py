"""Bound private scientific RPCs to a live Gateway effect window."""

from __future__ import annotations

import asyncio
import time

# Gateway permits expire after 30 seconds. Retain time for completion and
# clock skew across synchronized service hosts.
EFFECT_WINDOW_SECONDS = 20.0
EFFECT_DEADLINE_HEADER = "x-galadril-effect-deadline"
_RESPONSE_RESERVE_SECONDS = 2.0


def effect_deadline_headers(
    deadline: float, *, reserve_seconds: float = _RESPONSE_RESERVE_SECONDS
) -> dict[str, str]:
    """Convert the remaining monotonic budget into a private wire deadline."""
    available = deadline - asyncio.get_running_loop().time() - reserve_seconds
    if available <= 0:
        raise TimeoutError("Scientific effect budget is exhausted")
    expiry_ms = time.time_ns() // 1_000_000 + int(available * 1000)
    return {EFFECT_DEADLINE_HEADER: str(expiry_ms)}


def effect_request_timeout(value: str | None) -> float | None:
    """Clamp an optional caller deadline to a local monotonic budget."""
    if value is None:
        return None
    if len(value) != 13 or not value.isascii() or not value.isdecimal():
        raise ValueError("Invalid effect deadline")
    remaining_ms = int(value) - time.time_ns() // 1_000_000
    if remaining_ms <= 0:
        raise TimeoutError("Scientific effect budget is exhausted")
    return min(remaining_ms / 1000, EFFECT_WINDOW_SECONDS)
