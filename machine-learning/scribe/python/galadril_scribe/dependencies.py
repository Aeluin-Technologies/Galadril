"""Generation dependencies keep delegated credentials outside model arguments."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import httpx
from pydantic_ai_harness.ask_user import Answerer

from galadril_scribe.activity import WarningSource
from galadril_scribe.media import StorageMedia
from galadril_scribe.sandbox import Sandbox

if TYPE_CHECKING:
    from galadril_scribe.workflows import TaskGraph


class WebSearchBudget:
    """Share one event-loop-owned web allowance across all generation tasks."""

    __slots__ = ("_remaining", "_closed")

    def __init__(self, remaining: int = 0, *, closed: bool = False) -> None:
        if remaining < 0:
            raise ValueError("Web search allowance cannot be negative")
        self._remaining = remaining
        self._closed = closed

    @property
    def remaining(self) -> int:
        return self._remaining

    @property
    def closed(self) -> bool:
        return self._closed

    def close(self) -> None:
        """Permanently stop web dispatch for this generation."""
        self._closed = True

    def reserve(self, *, native: bool) -> int:
        """Charge a delegated search or up to four provider calls before yielding.

        A later failure or cancellation retains the charge because a request may
        already have reached the provider.
        """
        if self._closed:
            return 0
        reserved = min(self._remaining, 4 if native else 1)
        self._remaining -= reserved
        return reserved


@dataclass(slots=True)
class Dependencies:
    client: httpx.AsyncClient
    tools_url: str
    capability: str = field(repr=False)
    sandbox: Sandbox | None
    media: StorageMedia
    public_search: Callable[[str, int], Awaitable[str]] | None = None
    web_budget: WebSearchBudget = field(default_factory=WebSearchBudget)
    progress: Callable[[str], Awaitable[None]] | None = None
    web_enabled: bool = False
    warning: Callable[[WarningSource], Awaitable[None]] | None = None
    activity: Callable[[str], Awaitable[None]] | None = None
    redact: Callable[[str], str] | None = None
    answerer: Answerer | None = None
    web_approval: Callable[[str], Awaitable[bool]] | None = None
    web_requires_approval: bool = False
    web_external: bool = False
    tasks: TaskGraph | None = None
    provider_delay: int | None = None
    structured_answer: bool = False
    workspace_mcp_url: str | None = None
    workspace_mcp_resource: str = "https://mcp.gravitalia.com/workspace/mcp"
