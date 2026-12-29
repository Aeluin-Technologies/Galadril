"""MCP provider and delegated client interfaces for registered extensions."""

from galadril_mcp_core.authorization import ToolScopeRequired
from galadril_mcp_core.client import MCPUnavailable, delegated_call
from galadril_mcp_core.provider import Provider, SkillSource, skill_files
from galadril_mcp_core.response import (
    JSON_OBJECT,
    PROVIDER_RESPONSE_LIMIT,
    ResponseTooLarge,
    read_json,
)

__all__ = [
    "JSON_OBJECT",
    "MCPUnavailable",
    "PROVIDER_RESPONSE_LIMIT",
    "Provider",
    "ResponseTooLarge",
    "SkillSource",
    "ToolScopeRequired",
    "delegated_call",
    "read_json",
    "skill_files",
]
