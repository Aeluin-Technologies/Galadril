"""Typed contributions to a host-authenticated MCP namespace."""

from collections.abc import Callable
from dataclasses import dataclass

import httpx
from mcp.server.mcpserver import MCPServer

from galadril_mcp_core.skills import SkillSource as SkillSource
from galadril_mcp_core.skills import skill_files as skill_files


@dataclass(frozen=True, slots=True)
class Provider:
    """The host supplies authentication, transport and the shared HTTP client."""

    register: Callable[[MCPServer[None], httpx.AsyncClient], None]
    instructions: str
    skills: tuple[SkillSource, ...]
    scopes: tuple[str, ...]
