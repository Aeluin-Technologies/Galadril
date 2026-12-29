"""Contribute tools and nested resources via the public MCP contract."""

from importlib.resources import files

import httpx
from galadril_mcp_core.provider import Provider, SkillSource
from mcp.server.mcpserver import MCPServer

_RESOURCES = (
    "SKILL.md",
    "references/corpus.md",
    "references/sampling/procedure.md",
    "references/dataset/README.md",
    "references/dataset/LICENSE.md",
)


def tools() -> tuple[()]:
    """The host tests exercise only the external namespace."""
    return ()


def _register(server: MCPServer[None], http: httpx.AsyncClient) -> None:
    @server.tool()
    async def search_samples() -> list[str]:
        return ["example"]

    @server.tool()
    async def verify_sample() -> bool:
        return True

    @server.tool()
    async def search(query: str) -> str:
        return query


def provider(*, workspace: bool) -> Provider:
    """Require the contribution's scope even in a combined namespace."""
    root = files(__name__)
    skill = SkillSource(
        "survey-catalog",
        tuple((name, root.joinpath(name)) for name in _RESOURCES),
    )
    return Provider(
        _register,
        "Call verify_sample before citing a sample.",
        (skill,),
        ("survey:read",),
    )
