"""Exercise the MCP protocol transfer through the deployment-approved catalogue."""

import unittest
from collections.abc import AsyncIterator
from unittest.mock import patch

import httpx
import httpx2
from galadril_mcp_core.auth import GatewayVerifier, MCPAuth
from galadril_mcp_core.client import (
    McpToolContract,
    MCPUnavailable,
    delegated_tool_call,
    delegated_tool_catalogue,
)
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl, JsonValue, TypeAdapter

_ACCOUNTED_REQUEST = TypeAdapter(dict[str, str])
_SCHEMA = TypeAdapter(dict[str, JsonValue])


class _EmptyRedirectBody(httpx2.AsyncByteStream):
    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b""


class PluginToolsTest(unittest.IsolatedAsyncioTestCase):
    """The provider may propose tools but cannot expand the approved catalogue."""

    async def test_authenticated_neutral_provider_lists_and_runs_a_tool(
        self,
    ) -> None:
        capability = "signalprobe.mcp.find"
        origin = "https://mcp.example"
        audience = origin + "/signalprobe/mcp"
        parent, child = "a" * 64, "b" * 64
        active = True
        redirect_route = False
        invoked: list[str] = []
        forwarded: list[str] = []

        def gateway(request: httpx.Request) -> httpx.Response:
            body = _ACCOUNTED_REQUEST.validate_json(request.content)
            self.assertEqual(body["capability_id"], capability)
            self.assertEqual(body["resource"], audience)
            if body["operation"] == "mcp_delegate":
                self.assertEqual(
                    request.headers["authorization"], "Bearer " + parent
                )
                if not active:
                    return httpx.Response(403)
                return httpx.Response(
                    200, json={"token": child, "expires_in": 60}
                )
            self.assertEqual(body["operation"], "mcp_authorize")
            self.assertEqual(
                request.headers["authorization"], "Bearer " + child
            )
            return httpx.Response(
                200,
                json={
                    "active": active,
                    "subject": "fixture-user",
                    "tenant": "fixture-tenant",
                    "resource": audience,
                    "generation": "fixture-generation",
                    "scopes": ["signals:read"],
                    "expires_in": 60,
                },
            )

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(gateway)
        ) as http:
            authority = MCPAuth(
                issuer="https://issuer.example/",
                resource=audience,
                jwks_url="https://issuer.example/jwks",
                scopes=("signals:read",),
            )
            server = MCPServer[None](
                "Signalprobe",
                token_verifier=GatewayVerifier(
                    authority,
                    http,
                    "http://gateway/tools",
                    capability,
                ),
                auth=AuthSettings(
                    issuer_url=AnyHttpUrl(authority.issuer),
                    resource_server_url=AnyHttpUrl(audience),
                    required_scopes=["signals:read"],
                    validate_token_resource=True,
                ),
            )

            @server.tool()
            def count_signals(text: str) -> dict[str, int]:
                nonlocal active
                invoked.append(text)
                if text == "revoked during invocation":
                    active = False
                return {"words": len(text.split())}

            @server.tool()
            def unapproved() -> dict[str, int]:
                raise AssertionError("An unapproved tool must never run")

            definition = next(
                tool
                for tool in await server.list_tools()
                if tool.name == "count_signals"
            )
            approved = McpToolContract(
                name="count_signals",
                description="Count signal observations.",
                input_schema=_SCHEMA.validate_python(definition.input_schema),
                output_schema=_SCHEMA.validate_python(definition.output_schema),
            )
            app = server.streamable_http_app(
                stateless_http=True,
                json_response=True,
                streamable_http_path="/signalprobe/mcp",
                transport_security=TransportSecuritySettings(
                    enable_dns_rebinding_protection=True,
                    allowed_hosts=["mcp.example"],
                    allowed_origins=[origin],
                ),
            )
            provider = httpx2.ASGITransport(app=app)

            async def through_fixture(
                _transport: httpx2.AsyncHTTPTransport, request: httpx2.Request
            ) -> httpx2.Response:
                self.assertEqual(
                    request.headers["authorization"], "Bearer " + child
                )
                self.assertEqual(request.url.host, "mcp.example")
                forwarded.append(request.url.path)
                body = _SCHEMA.validate_json(request.content)
                if redirect_route and body.get("method") == "tools/call":
                    return httpx2.Response(
                        307,
                        headers={"location": "/alternate"},
                        request=request,
                        stream=_EmptyRedirectBody(),
                    )
                return await provider.handle_async_request(request)

            async def catalogue(
                binding: McpToolContract,
            ) -> tuple[McpToolContract, ...]:
                return await delegated_tool_catalogue(
                    http,
                    "http://gateway/tools",
                    parent,
                    capability_id=capability,
                    resource=audience,
                    endpoint=audience,
                    approved_tools=(binding,),
                )

            async with app.router.lifespan_context(app):
                with patch.object(
                    httpx2.AsyncHTTPTransport,
                    "handle_async_request",
                    autospec=True,
                    side_effect=through_fixture,
                ) as transport:
                    found = await catalogue(approved)
                    mismatched = McpToolContract(
                        name=approved.name,
                        description=approved.description,
                        input_schema={"type": "object"},
                    )
                    with self.assertRaisesRegex(MCPUnavailable, "schema"):
                        await catalogue(mismatched)

                    async def call(
                        binding: McpToolContract,
                        tool: str,
                        text: str = "one two three four five six",
                    ) -> dict[str, JsonValue]:
                        return await delegated_tool_call(
                            http,
                            "http://gateway/tools",
                            parent,
                            capability_id=capability,
                            resource=audience,
                            endpoint=audience,
                            approved_tool=binding,
                            tool=tool,
                            arguments={"text": text},
                        )

                    with self.assertRaisesRegex(MCPUnavailable, "input schema"):
                        await call(mismatched, approved.name)
                    mismatched_output = McpToolContract(
                        name=approved.name,
                        description=approved.description,
                        input_schema=approved.input_schema,
                        output_schema={"type": "object"},
                    )
                    with self.assertRaisesRegex(
                        MCPUnavailable, "output schema"
                    ):
                        await call(mismatched_output, approved.name)
                    reached = transport.await_count
                    with self.assertRaises(MCPUnavailable):
                        await call(approved, "unapproved")
                    self.assertEqual(transport.await_count, reached)
                    result = await call(approved, approved.name)
                    redirect_route = True
                    with self.assertRaises(MCPUnavailable):
                        await call(approved, approved.name)
                    self.assertTrue(forwarded)
                    self.assertEqual(set(forwarded), {"/signalprobe/mcp"})
                    redirect_route = False
                    with self.assertRaises(MCPUnavailable):
                        await call(
                            approved, approved.name, "revoked during invocation"
                        )
                    reached = transport.await_count
                    active = False
                    with self.assertRaises(MCPUnavailable):
                        await catalogue(approved)
                    with self.assertRaises(MCPUnavailable):
                        await call(approved, approved.name)
                    self.assertEqual(transport.await_count, reached)

        self.assertEqual(found, (approved,))
        self.assertEqual(result, {"words": 6})
        self.assertEqual(
            invoked,
            ["one two three four five six", "revoked during invocation"],
        )


if __name__ == "__main__":
    unittest.main()
