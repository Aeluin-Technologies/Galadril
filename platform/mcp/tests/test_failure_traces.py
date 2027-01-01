"""Verify redacted failure spans at the Gateway and MCP transport boundaries."""

import unittest
from contextlib import nullcontext
from unittest.mock import patch

import httpx
import httpx2
from galadril_mcp_core.client import MCPUnavailable, delegated_call
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.trace import StatusCode


class FailureTraces(unittest.IsolatedAsyncioTestCase):
    async def check_failure(
        self,
        reason: str,
        kind: str,
        *,
        gateway: int = 200,
        failure: Exception | None = None,
        outcome: str | None = None,
        status: int | None = None,
    ) -> None:
        exporter = InMemorySpanExporter()
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        self.addCleanup(provider.shutdown)

        def grant(request: httpx.Request) -> httpx.Response:
            if gateway == 0:
                raise httpx.ReadTimeout("PRIVATE gateway")
            return httpx.Response(
                gateway, json={"token": "a" * 64, "expires_in": 60}
            )

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(grant)
        ) as http:
            with (
                patch(
                    "galadril_mcp_core.client.trace.get_tracer",
                    return_value=provider.get_tracer("test"),
                ),
                patch(
                    "galadril_mcp_core.client._call",
                    side_effect=failure,
                    return_value={"status": outcome},
                ) as call,
                self.assertRaises(MCPUnavailable)
                if outcome is None
                else nullcontext(),
            ):
                result = await delegated_call(
                    http,
                    "http://gateway/PRIVATE",
                    "PRIVATE parent",
                    capability_id="example.mcp.read",
                    resource="https://mcp.example/PRIVATE",
                    endpoint="http://provider/PRIVATE",
                    tool="search",
                    arguments={"query": "PRIVATE facts"},
                )
                if outcome is not None:
                    self.assertEqual(result, {"status": outcome})
            self.assertEqual(call.call_count, int(gateway == 200))
        (span,) = exporter.get_finished_spans()
        self.assertEqual(span.status.status_code, StatusCode.ERROR)
        self.assertNotIn("PRIVATE", span.to_json())
        self.assertNotIn("a" * 64, span.to_json())
        attributes = span.attributes or {}
        self.assertEqual(attributes.get("mcp.failure.reason"), reason)
        self.assertEqual(attributes.get("error.type"), kind)
        self.assertEqual(attributes.get("mcp.failure.http_status"), status)

    async def test_delegation_fails_before_the_provider(self) -> None:
        await self.check_failure("gateway_transport", "timeout", gateway=0)
        await self.check_failure(
            "delegation_rejected", "access_denied", gateway=403, status=403
        )

    async def test_transport_distinguishes_nested_failures(self) -> None:
        for error, kind in (
            (httpx2.ReadTimeout("PRIVATE"), "timeout"),
            (httpx2.ConnectError("PRIVATE"), "connection"),
        ):
            await self.check_failure(
                "provider_transport",
                kind,
                failure=ExceptionGroup("PRIVATE", [error]),
            )

    async def test_provider_http_status_remains_visible_without_payloads(
        self,
    ) -> None:
        for status, kind in (
            (401, "authentication"),
            (429, "rate_limited"),
            (503, "upstream"),
        ):
            error = httpx2.HTTPStatusError(
                "PRIVATE",
                request=httpx2.Request("POST", "http://provider/PRIVATE"),
                response=httpx2.Response(status, text="PRIVATE"),
            )
            await self.check_failure(
                "provider_transport", kind, failure=error, status=status
            )

    async def test_explicit_outage_preserves_the_provider_response(
        self,
    ) -> None:
        for outcome in ("unavailable", "rate_limited"):
            await self.check_failure(
                "provider_result", outcome, outcome=outcome
            )

    async def test_mixed_causes_do_not_imply_a_single_status(self) -> None:
        await self.check_failure(
            "provider_transport",
            "multiple_failures",
            failure=ExceptionGroup(
                "PRIVATE",
                [httpx.ReadTimeout("PRIVATE"), httpx.ConnectError("PRIVATE")],
            ),
        )

    async def test_http_denial_survives_mcp_session_initialization(
        self,
    ) -> None:
        def grant(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, json={"token": "a" * 64, "expires_in": 60}
            )

        def denied(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(401, text="PRIVATE body")

        constructor = httpx2.AsyncClient

        def local(
            *, headers: dict[str, str], timeout: float, trust_env: bool
        ) -> httpx2.AsyncClient:
            return constructor(
                transport=httpx2.MockTransport(denied),
                headers=headers,
                timeout=timeout,
                trust_env=trust_env,
            )

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(grant)
        ) as http:
            with (
                patch(
                    "galadril_mcp_core.client.httpx2.AsyncClient",
                    side_effect=local,
                ),
                self.assertRaises(MCPUnavailable) as failure,
            ):
                await delegated_call(
                    http,
                    "http://gateway/PRIVATE",
                    "PRIVATE parent",
                    capability_id="example.mcp.read",
                    resource="https://mcp.example/PRIVATE",
                    endpoint="http://provider/PRIVATE",
                    tool="search",
                    arguments={"query": "PRIVATE facts"},
                )
            self.assertEqual(failure.exception.status, 401)
            self.assertEqual(failure.exception.kind, "authentication")
            self.assertNotIn("PRIVATE", str(failure.exception))

    async def test_result_rejection_has_no_invented_http_status(self) -> None:
        await self.check_failure(
            "provider_result", "unconfirmed", failure=MCPUnavailable("PRIVATE")
        )


if __name__ == "__main__":
    unittest.main()
