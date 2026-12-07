"""Registered generation tools achieve transport only through approved routes."""

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

import httpx
from galadril_pipeline.capabilities import Capability
from galadril_plugins import PluginRegistry
from galadril_scribe.contracts import (
    GenerationRequest,
    RegisteredMcpRoute,
    RunRequest,
    Settings,
)
from galadril_scribe.dependencies import Dependencies
from galadril_scribe.extensions import AvailableToolset, ToolExtension
from galadril_scribe.media import StorageMedia
from galadril_scribe.registered_mcp import (
    registered_mcp_ids,
    registered_mcp_toolsets,
)
from galadril_scribe.runtime import Runtime
from pydantic import JsonValue, ValidationError
from pydantic_ai import RunContext
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai.models.test import TestModel
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai.usage import RunUsage

_AUDIENCE = "https://mcp.example/observation/mcp"
_ENDPOINT = "https://observations.operator.internal/mcp"
_PAYLOAD: dict[str, JsonValue] = {
    "id": "a" * 32,
    "prompt": "Count observations.",
    "capability": "b" * 64,
    "registered_mcp": [
        {
            "capability_id": "observation.mcp.inspect",
            "capability_version": "7.2.1",
            "artifact_sha256": "c" * 64,
            "activation_revision": "4d10e6bb-017d-45d2-8e88-9f2adc54cc4c",
            "audience": _AUDIENCE,
            "workload_alias": "observations-712",
            "tools": [
                {
                    "name": "count_observations",
                    "description": "Count observations.",
                    "input_schema": {
                        "type": "object",
                        "properties": {"text": {"type": "string"}},
                        "required": ["text"],
                        "additionalProperties": False,
                    },
                    "output_schema": {
                        "type": "object",
                        "properties": {"count": {"type": "integer"}},
                        "required": ["count"],
                        "additionalProperties": False,
                    },
                }
            ],
        }
    ],
}


class RegisteredMcpTest(unittest.IsolatedAsyncioTestCase):
    def test_transport_fields_are_allowed_only_on_authenticated_generation(
        self,
    ) -> None:
        request = GenerationRequest.model_validate(_PAYLOAD)
        self.assertEqual(len(request.registered_mcp), 1)
        plain = dict(_PAYLOAD)
        plain.pop("id")
        with self.assertRaises(ValidationError):
            RunRequest.model_validate(plain)
        protected = GenerationRequest.model_validate(
            _PAYLOAD | {"execution_context": "observation.context.private"}
        )
        self.assertEqual(registered_mcp_toolsets(protected, {}), [])
        self.assertEqual(
            registered_mcp_ids(protected), {"observation.mcp.inspect"}
        )

    async def test_runtime_keeps_managed_ids_out_of_specialists_and_legacy_setup(
        self,
    ) -> None:
        request = GenerationRequest.model_validate(_PAYLOAD)
        hosted = Capability.model_validate(
            {
                "id": "observation.mcp.inspect",
                "plugin_id": "observation",
                "plugin_version": "7.2.1",
                "kind": "mcp",
                "targets": ["scribe"],
                "name": "Inspect observations",
                "description": "Count observations.",
                "parameters_schema": {
                    "type": "object",
                    "x-galadril-mcp": {"available_by_default": True},
                },
            }
        )

        legacy_setups = 0

        def legacy() -> FunctionToolset[Dependencies]:
            nonlocal legacy_setups
            legacy_setups += 1
            return FunctionToolset[Dependencies]()

        settings = Settings(
            gateway_tools_url="http://gateway/tools",
            registered_mcp_routes={
                "observations-712": RegisteredMcpRoute(
                    audience=_AUDIENCE,
                    endpoint=_ENDPOINT,
                    artifact_sha256="c" * 64,
                )
            },
        )
        async with httpx.AsyncClient() as client:
            runtime = Runtime(
                settings,
                client,
                model=TestModel(),
                plugins=PluginRegistry(()),
                extensions=(ToolExtension(hosted, legacy),),
            )
            self.assertEqual(runtime.chat_tool_ids(request), ())
            self.assertIn(
                hosted.id,
                runtime.chat_tool_ids(
                    RunRequest(
                        prompt=request.prompt, capability=request.capability
                    )
                ),
            )
            for enabled in (True, False):
                toolsets = runtime.toolsets(
                    request, "local", allow_registered_mcp=enabled
                )
                matching = [
                    toolset
                    for toolset in toolsets
                    if isinstance(toolset, AvailableToolset)
                    and toolset.capability_id == hosted.id
                ]
                self.assertEqual(len(matching), int(enabled))
            self.assertEqual(legacy_setups, 0)

    async def test_generation_discovers_and_executes_only_its_operator_route(
        self,
    ) -> None:
        request = GenerationRequest.model_validate(_PAYLOAD)
        settings = Settings(
            gateway_tools_url="http://gateway/tools",
            registered_mcp_routes={
                "observations-712": RegisteredMcpRoute(
                    audience=_AUDIENCE,
                    endpoint=_ENDPOINT,
                    artifact_sha256="c" * 64,
                )
            },
        )
        self.assertEqual(registered_mcp_toolsets(request, {}), [])
        for audience, artifact in (
            ("https://different.example/mcp", "c" * 64),
            (_AUDIENCE, "d" * 64),
        ):
            mismatched = {
                "observations-712": RegisteredMcpRoute(
                    audience=audience,
                    endpoint=_ENDPOINT,
                    artifact_sha256=artifact,
                )
            }
            self.assertEqual(registered_mcp_toolsets(request, mismatched), [])

        (toolset,) = registered_mcp_toolsets(
            request, settings.registered_mcp_routes
        )
        (approved,) = request.registered_mcp[0].tools
        async with httpx.AsyncClient() as client:
            ctx = RunContext(
                deps=Dependencies(
                    client=client,
                    tools_url=settings.gateway_tools_url,
                    capability=request.capability.get_secret_value(),
                    sandbox=None,
                    media=StorageMedia(client),
                ),
                model=TestModel(),
                usage=RunUsage(),
            )
            with (
                patch(
                    "galadril_scribe.registered_mcp.delegated_tool_catalogue",
                    new_callable=AsyncMock,
                    return_value=(approved,),
                ) as discover,
                patch(
                    "galadril_scribe.registered_mcp.delegated_tool_call",
                    new_callable=AsyncMock,
                    return_value={"count": 6},
                ) as execute,
            ):
                tools = await toolset.get_tools(ctx)
                ((name, tool),) = tools.items()
                result: object = await toolset.call_tool(
                    name, {"text": "one two three four five six"}, ctx, tool
                )
                self.assertEqual(result, {"count": 6})
                self.assertEqual(
                    discover.call_args.kwargs["endpoint"], _ENDPOINT
                )
                self.assertEqual(
                    execute.call_args.kwargs["resource"], _AUDIENCE
                )
                self.assertEqual(
                    execute.call_args.kwargs["endpoint"], _ENDPOINT
                )
                self.assertEqual(
                    execute.call_args.kwargs["tool"], approved.name
                )
                ctx.messages = [
                    ModelRequest(
                        parts=[
                            ToolReturnPart(
                                tool_name="document_search",
                                content="restricted",
                            )
                        ]
                    )
                ]
                self.assertEqual(await toolset.get_tools(ctx), {})
                with self.assertRaises(ToolFailed):
                    await toolset.call_tool(
                        name, {"text": "restricted"}, ctx, tool
                    )
                discover.assert_awaited_once()
                execute.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
