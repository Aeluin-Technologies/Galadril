"""Expose exact Registry tools using generation-scoped Gateway grants."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping

from galadril_mcp_core.client import (
    McpToolContract,
    delegated_tool_call,
    delegated_tool_catalogue,
)
from galadril_plugin_sdk.validation import (
    compile_parameters,
    validate_parameters,
)
from pydantic import JsonValue, TypeAdapter
from pydantic_ai import RunContext, Tool
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.messages import NativeToolReturnPart, ToolReturnPart
from pydantic_ai.toolsets.abstract import ToolsetTool
from structlog.stdlib import get_logger

from galadril_scribe.contracts import (
    GenerationRequest,
    RegisteredMcpDescriptor,
    RegisteredMcpRoute,
    RunRequest,
)
from galadril_scribe.dependencies import Dependencies
from galadril_scribe.extensions import AvailableToolset, MediatedToolset

_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])
logger = get_logger(__name__)


def _has_unreleased_evidence(ctx: RunContext[Dependencies]) -> bool:
    # Prior tool outputs have no transfer proof for this workload's audience.
    return any(
        isinstance(part, (ToolReturnPart, NativeToolReturnPart))
        for message in ctx.messages
        for part in message.parts
    )


def _remote_tool(
    binding: RegisteredMcpDescriptor,
    route: RegisteredMcpRoute,
    approved: McpToolContract,
) -> Tool[Dependencies]:
    # The model's tool name is bounded independently of MCP's naming rules.
    identifier = binding.capability_id + ":" + approved.name
    digest = hashlib.sha256(identifier.encode()).hexdigest()[:16]
    label = re.sub(r"[^a-zA-Z0-9_-]", "_", approved.name)[:41]
    name = f"mcp_{label}_{digest}"
    validator = compile_parameters(approved.input_schema)
    result_validator = (
        compile_parameters(approved.output_schema)
        if approved.output_schema is not None
        else None
    )

    async def invoke(
        ctx: RunContext[Dependencies], /, **arguments: object
    ) -> dict[str, JsonValue]:
        if _has_unreleased_evidence(ctx):
            raise ToolFailed(
                "This evidence has no transfer approval for the MCP workload."
            )
        try:
            values = _JSON_OBJECT.validate_python(arguments, strict=True)
            validate_parameters(validator, values)
        except ValueError:
            raise ToolFailed(
                "Arguments do not match the approved MCP tool contract."
            ) from None
        result = await delegated_tool_call(
            ctx.deps.client,
            ctx.deps.tools_url,
            ctx.deps.capability,
            capability_id=binding.capability_id,
            resource=binding.audience,
            endpoint=route.endpoint,
            approved_tool=approved,
            tool=approved.name,
            arguments=values,
        )
        if result_validator is not None:
            validate_parameters(result_validator, result)
        return result

    return Tool[Dependencies].from_schema(
        invoke,
        name=name,
        description=approved.description,
        json_schema=approved.input_schema,
        takes_ctx=True,
    )


class _RegisteredToolset(MediatedToolset):
    def __init__(
        self, binding: RegisteredMcpDescriptor, route: RegisteredMcpRoute
    ) -> None:
        super().__init__(
            tools=tuple(
                _remote_tool(binding, route, item) for item in binding.tools
            ),
            id=binding.capability_id,
        )
        self.binding = binding
        self.route = route

    async def get_tools(
        self, ctx: RunContext[Dependencies]
    ) -> dict[str, ToolsetTool[Dependencies]]:
        """Corroborate the exact activated catalogue before showing tools."""
        if _has_unreleased_evidence(ctx):
            return {}
        await delegated_tool_catalogue(
            ctx.deps.client,
            ctx.deps.tools_url,
            ctx.deps.capability,
            capability_id=self.binding.capability_id,
            resource=self.binding.audience,
            endpoint=self.route.endpoint,
            approved_tools=self.binding.tools,
        )
        return await super().get_tools(ctx)


def registered_mcp_ids(request: RunRequest) -> frozenset[str]:
    """The registered path owns its IDs even when its toolset is unavailable."""
    if not isinstance(request, GenerationRequest):
        return frozenset()
    return frozenset(
        binding.capability_id for binding in request.registered_mcp
    )


def registered_mcp_toolsets(
    request: RunRequest, routes: Mapping[str, RegisteredMcpRoute]
) -> list[AvailableToolset]:
    """Construct only the approved tools selected for this generation."""
    if not isinstance(request, GenerationRequest) or (
        request.execution_context is not None
        or request.graph_context is not None
        or request.attachments
        or request.history
        or request.resume_state is not None
        or request.project_instructions
        or request.user_instructions
    ):
        return []
    result: list[AvailableToolset] = []
    for binding in request.registered_mcp:
        route = routes.get(binding.workload_alias)
        if (
            route is None
            or route.audience != binding.audience
            or route.artifact_sha256 != binding.artifact_sha256
        ):
            logger.warning(
                "scribe.registered_mcp.route_unavailable",
                capability_id=binding.capability_id,
            )
            continue
        result.append(
            AvailableToolset(
                _RegisteredToolset(binding, route),
                binding.capability_id,
                timeout_seconds=90,
            )
        )
    return result
