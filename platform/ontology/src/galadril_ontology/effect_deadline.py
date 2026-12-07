"""Bound private scientific RPCs to a live Gateway effect window."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from uuid import uuid4

from .errors import GolUnavailable

# Gateway permits expire after 30 seconds. Retain time for completion and
# clock skew across synchronized service hosts.
EFFECT_WINDOW_SECONDS = 20.0
EFFECT_DEADLINE_HEADER = "x-galadril-effect-deadline"
EFFECT_REQUEST_HEADER = "x-galadril-effect-request-id"
EFFECT_COMPLETE_HEADER = "x-galadril-effect-complete-id"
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


class RemoteEffect:
    """Track one attempted transfer until the trusted service confirms completion.

    The wire deadline limits receiver admission. It does not prove that native
    work stopped or that a third-party provider discarded a request. Without a
    terminal response, Gateway retains the unfinished permit until expiry and
    invalidates the calculation.
    """

    __slots__ = ("_deadline", "_request_id", "_settled")

    def __init__(self) -> None:
        self._deadline: float | None = None
        self._request_id: str | None = None
        self._settled = False

    @property
    def pending(self) -> bool:
        """A dispatched attempt has an unknown physical outcome."""
        return self._request_id is not None and not self._settled

    @property
    def settled(self) -> bool:
        """Whether the target returned terminal evidence for this attempt."""
        return self._settled

    def request_headers(
        self,
        deadline: float,
        *,
        reserve_seconds: float = _RESPONSE_RESERVE_SECONDS,
    ) -> dict[str, str]:
        """Mark as dispatched before entering the transport."""
        if self._request_id is not None:
            raise GolUnavailable(
                "Scientific effect request was already dispatched"
            )
        headers = effect_deadline_headers(
            deadline, reserve_seconds=reserve_seconds
        )
        self._deadline = deadline
        self._request_id = uuid4().hex
        headers[EFFECT_REQUEST_HEADER] = self._request_id
        return headers

    def confirm(self, values: Sequence[str]) -> None:
        """Accept exactly one matching proof after reading the entire response."""
        if self._request_id is None or list(values) != [self._request_id]:
            raise GolUnavailable("Scientific effect completion unavailable")
        if (
            self._deadline is None
            or asyncio.get_running_loop().time() >= self._deadline
        ):
            raise TimeoutError("Scientific effect completion arrived too late")
        self._settled = True
