"""One generation, one root. Model arguments can only refine the ranking query."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable

import httpx
from galadril_plugin_sdk.instances import InstanceHit
from pydantic_ai import RunContext
from pydantic_ai.toolsets import FunctionToolset

from galadril_scribe.dependencies import Dependencies
from galadril_scribe.instance_retrieval import ProfiledModelContext
from galadril_scribe.mcp_transport import dependency_request

type Rank = Callable[
    [str, str, Callable[[], Awaitable[ProfiledModelContext]]],
    Awaitable[tuple[InstanceHit, ...]],
]


async def rank_references(
    deps: Dependencies, query: str, root: str, rank: Rank
) -> str:
    """Supply fresh Gateway checks to the ranker and publish reference hits only."""

    async def load() -> ProfiledModelContext:
        response = await dependency_request(
            deps, {"operation": "plugin_context"}, timeout=10
        )
        if response.status_code != 200 or len(response.content) > 262144:
            raise ValueError("Context unavailable")
        return ProfiledModelContext.model_validate_json(response.content)

    try:
        if not query.strip() or len(query.encode()) > 2048:
            raise ValueError("Invalid query")
        hits = await rank(query, root, load)
        return json.dumps([hit.model_dump(mode="json") for hit in hits])
    except (ValueError, httpx.HTTPError):
        return '{"status":"unavailable"}'


def plugin_toolset(root: str, rank: Rank) -> FunctionToolset[Dependencies]:
    """Bind the host-selected root outside tool arguments and replay history."""

    async def related_instances(
        ctx: RunContext[Dependencies], query: str
    ) -> str:
        """Rank related plugin references. Associations are suggestions, never assertions."""
        return await rank_references(ctx.deps, query, root, rank)

    return FunctionToolset[Dependencies](tools=[related_instances], timeout=35)
