"""A configured MCP transport must never fall back to native tool execution."""

import unittest
from collections.abc import AsyncIterator
from contextlib import nullcontext
from unittest.mock import AsyncMock, Mock, patch

import httpx
from galadril_mcp_core.client import MCPUnavailable, delegated_call
from galadril_scribe.mcp_transport import tool_request


class MCPTransportTest(unittest.IsolatedAsyncioTestCase):
    async def test_plugin_context_is_host_only(self) -> None:
        """A delegated tool result must never contain a raw instance payload."""
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                Mock(return_value=httpx.Response(403))
            )
        ) as client:
            with patch(
                "galadril_scribe.mcp_transport.delegated_call"
            ) as delegated:
                for operation in ("plugin_context", "plugin_facts"):
                    response = await tool_request(
                        client,
                        "http://gateway/tools",
                        "parent",
                        {"operation": operation},
                        endpoint="http://mcp/workspace/mcp",
                        resource="https://mcp.example/workspace/mcp",
                    )
                    delegated.assert_not_awaited()
                    self.assertEqual(response.status_code, 403)

    async def test_delegation_stops_reading_at_the_response_budget(
        self,
    ) -> None:
        """Close an oversized Gateway response before opening the provider."""
        received = 0
        closed = False

        class GrantStream(httpx.AsyncByteStream):
            async def __aiter__(self) -> AsyncIterator[bytes]:
                nonlocal received
                chunk = b" " * 1024
                for _ in range(8):
                    received += len(chunk)
                    yield chunk

            async def aclose(self) -> None:
                nonlocal closed
                closed = True

        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.headers["accept-encoding"], "identity")
            return httpx.Response(
                200,
                headers={"content-encoding": encoding},
                stream=GrantStream(),
            )

        for encoding, expected_received in (
            ("identity", 5 * 1024),
            ("gzip", 0),
        ):
            received = 0
            closed = False
            with self.subTest(encoding=encoding):
                async with httpx.AsyncClient(
                    transport=httpx.MockTransport(handler)
                ) as http:
                    with patch("galadril_mcp_core.client._call") as provider:
                        with self.assertRaises(MCPUnavailable):
                            await delegated_call(
                                http,
                                "http://gateway/tools",
                                "parent",
                                capability_id="core.mcp.workspace",
                                endpoint="http://mcp/workspace/mcp",
                                resource="https://mcp.example/workspace/mcp",
                                tool="invoke_tool",
                                arguments={},
                            )
                        provider.assert_not_called()

                self.assertTrue(closed)
                self.assertEqual(received, expected_received)

    async def test_rejects_malformed_grants_before_calling_mcp(self) -> None:
        """Requires the Gateway wire contract before opening provider transport."""
        for grant in (
            {"token": "a" * 64, "expires_in": "60"},
            {"token": "z" * 64, "expires_in": 60},
        ):
            transport = httpx.MockTransport(
                Mock(return_value=httpx.Response(200, json=grant))
            )
            with self.subTest(grant=grant):
                async with httpx.AsyncClient(transport=transport) as client:
                    with patch("galadril_mcp_core.client._call") as provider:
                        with self.assertRaises(MCPUnavailable):
                            await delegated_call(
                                client,
                                "http://gateway/tools",
                                "parent",
                                capability_id="core.mcp.workspace",
                                endpoint="http://mcp/workspace/mcp",
                                resource="https://mcp.example/workspace/mcp",
                                tool="invoke_tool",
                                arguments={},
                            )
                        provider.assert_not_called()

    async def test_delegated_call_traces_the_failing_boundary(self) -> None:
        for reason, status, failure in (
            ("delegation_rejected", 403, None),
            (
                "provider_result",
                200,
                MCPUnavailable("private provider response"),
            ),
            ("provider_transport", 200, httpx.ConnectError("private endpoint")),
        ):
            with self.subTest(reason=reason):
                client = httpx.AsyncClient(
                    transport=httpx.MockTransport(
                        Mock(
                            return_value=httpx.Response(
                                status,
                                json={"token": "a" * 64, "expires_in": 60},
                            )
                        )
                    )
                )
                record_attribute = Mock()
                record_status = Mock()
                span = Mock(
                    set_attribute=record_attribute, set_status=record_status
                )
                tracer = Mock(
                    start_as_current_span=Mock(return_value=nullcontext(span))
                )
                with (
                    patch(
                        "galadril_mcp_core.client.trace.get_tracer",
                        return_value=tracer,
                    ),
                    patch(
                        "galadril_mcp_core.client._call", side_effect=failure
                    ),
                ):
                    async with client:
                        with self.assertRaises(MCPUnavailable):
                            await delegated_call(
                                client,
                                "http://gateway/tools",
                                "parent",
                                capability_id="core.mcp.workspace",
                                endpoint="http://mcp/workspace/mcp",
                                resource="https://mcp.example/workspace/mcp",
                                tool="invoke_tool",
                                arguments={},
                            )
                    record_attribute.assert_any_call(
                        "mcp.failure.reason", reason
                    )
                    record_status.assert_called_once()

    async def test_workspace_calls_use_mcp_and_keep_control_operations_local(
        self,
    ) -> None:
        async def gateway(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.path, "/internal/chat/tools")
            self.assertIn(b'"agent_state"', request.content)
            return httpx.Response(200, json={"revision": 1})

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(gateway)
        ) as client:
            with patch(
                "galadril_scribe.mcp_transport.delegated_call",
                new_callable=AsyncMock,
            ) as call:
                call.return_value = {"value": [{"id": "account"}]}
                result = await tool_request(
                    client,
                    "http://gateway/internal/chat/tools",
                    "parent",
                    {
                        "operation": "email",
                        "request": {"operation": "accounts"},
                    },
                    endpoint="http://mcp/workspace/mcp",
                    resource="https://mcp.example/workspace/mcp",
                )
                self.assertEqual(result.json(), [{"id": "account"}])
                call.assert_awaited_once_with(
                    client,
                    "http://gateway/internal/chat/tools",
                    "parent",
                    capability_id="core.mcp.workspace",
                    resource="https://mcp.example/workspace/mcp",
                    endpoint="http://mcp/workspace/mcp",
                    tool="invoke_tool",
                    arguments={
                        "request": {
                            "operation": "email",
                            "request": {"operation": "accounts"},
                        }
                    },
                )
                await tool_request(
                    client,
                    "http://gateway/internal/chat/tools",
                    "parent",
                    {"operation": "agent_state", "key": "checkpoint"},
                    endpoint="http://mcp/workspace/mcp",
                    resource="https://mcp.example/workspace/mcp",
                )
                self.assertEqual(call.await_count, 1)

    async def test_transport_failure_never_replays_a_mutation_via_native_http(
        self,
    ) -> None:
        async def forbidden(request: httpx.Request) -> httpx.Response:
            self.fail("MCP failure must not trigger a native fallback")

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(forbidden)
        ) as client:
            with patch(
                "galadril_scribe.mcp_transport.delegated_call",
                new_callable=AsyncMock,
                side_effect=MCPUnavailable("unavailable"),
            ):
                response = await tool_request(
                    client,
                    "http://gateway/tools",
                    "parent",
                    {"operation": "compile_document", "request": {}},
                    endpoint="http://mcp/workspace/mcp",
                    resource="https://mcp.example/workspace/mcp",
                )
                self.assertEqual(response.status_code, 503)


if __name__ == "__main__":
    unittest.main()
