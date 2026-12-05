"""Exchange generation authority for a short-lived, single-resource MCP grant."""

from __future__ import annotations

import json
import re
from typing import Literal
from urllib.parse import urlsplit

import httpx
import httpx2
from mcp import Client, MCPError
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult, RequestParamsMeta
from opentelemetry import trace
from opentelemetry.trace.propagation.tracecontext import (
    TraceContextTextMapPropagator,
)
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    SecretStr,
    TypeAdapter,
    field_validator,
)

_MAX_RESULT_SIZE = 262144
_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


class MCPUnavailable(RuntimeError):
    """An MCP call failed without confirming any result."""


class _Grant(BaseModel):
    """Carries a short-lived native bearer issued by Gateway."""

    model_config = ConfigDict(
        extra="forbid", strict=True, hide_input_in_errors=True
    )
    token: SecretStr
    expires_in: int = Field(ge=1, le=90)

    @field_validator("token")
    @classmethod
    def canonical_token(cls, value: SecretStr) -> SecretStr:
        """Check the native token shape before constructing a bearer header."""
        if re.fullmatch(r"[0-9a-f]{64}", value.get_secret_value()) is None:
            raise ValueError("Gateway returned an invalid MCP bearer")

        return value


class _StructuredResult(BaseModel):
    """Parses the SDK's untyped structured content as public JSON evidence."""

    model_config = ConfigDict(
        from_attributes=True, strict=True, hide_input_in_errors=True
    )
    structured_content: dict[str, JsonValue] | None


def _public_result(result: CallToolResult) -> dict[str, JsonValue]:
    """Accept bounded structured output without treating tool errors as evidence."""
    if result.is_error:
        raise MCPUnavailable("MCP provider did not confirm a result")

    try:
        value = _StructuredResult.model_validate(result).structured_content
        if value is None:
            texts = [
                item.text for item in result.content if item.type == "text"
            ]
            if len(texts) != 1 or len(texts[0]) > _MAX_RESULT_SIZE:
                raise MCPUnavailable("MCP result exceeds limit")
            value = _JSON_OBJECT.validate_json(texts[0], strict=True)

        if len(json.dumps(value, allow_nan=False)) > _MAX_RESULT_SIZE:
            raise MCPUnavailable("MCP result exceeds limit")
    except ValueError:
        raise MCPUnavailable("MCP result is invalid") from None

    return value


async def _call(
    grant: _Grant,
    resource: str,
    endpoint: str,
    tool: str,
    arguments: dict[str, JsonValue],
) -> dict[str, JsonValue]:
    """Keep the attenuated token inside the transport, outside tool arguments."""
    async with httpx2.AsyncClient(
        headers={
            "authorization": "Bearer " + grant.token.get_secret_value(),
            "host": urlsplit(resource).netloc,
        },
        timeout=40,
        trust_env=False,
    ) as transport:
        async with Client(
            streamable_http_client(
                endpoint, http_client=transport, terminate_on_close=False
            ),
            read_timeout_seconds=40,
        ) as client:
            metadata: RequestParamsMeta = {}
            TraceContextTextMapPropagator().inject(metadata)
            result = await client.call_tool(
                tool, arguments, meta=metadata or None
            )
    return _public_result(result)


async def delegated_call(
    http: httpx.AsyncClient,
    gateway: str,
    generation_capability: str,
    *,
    capability_id: str,
    resource: str,
    endpoint: str,
    tool: str,
    arguments: dict[str, JsonValue],
) -> dict[str, JsonValue]:
    """Exchange authority with Gateway before invoking a registered MCP resource.

    Args:
        http: Internal client used only for Gateway delegation.
        gateway: Operator-configured Gateway tool endpoint.
        generation_capability: Parent authority, never forwarded to the MCP.
        capability_id: Registered capability selected for this generation.
        resource: Exact OAuth resource from the trusted capability binding.
        endpoint: Operator-configured route to that resource.
        tool: Registered remote tool name.
        arguments: Public tool arguments, excluding transport credentials.

    Returns:
        Confirmed, bounded tool output.

    Raises:
        MCPUnavailable: Delegation or MCP execution did not confirm a result.
    """
    with trace.get_tracer("galadril.mcp").start_as_current_span(
        "mcp.client.call",
        attributes={"mcp.id": capability_id, "mcp.tool": tool},
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        reason: Literal[
            "gateway_transport",
            "delegation_rejected",
            "delegation_response",
            "provider_transport",
            "provider_result",
        ] = "gateway_transport"
        try:
            body = bytearray()
            async with http.stream(
                "POST",
                gateway,
                headers={
                    "authorization": "Bearer " + generation_capability,
                    "accept-encoding": "identity",
                },
                json={
                    "operation": "mcp_delegate",
                    "capability_id": capability_id,
                    "resource": resource,
                },
                timeout=15,
                follow_redirects=False,
            ) as response:
                if response.status_code != 200:
                    reason = "delegation_rejected"
                    span.set_attribute(
                        "mcp.failure.http_status", response.status_code
                    )
                    raise MCPUnavailable("MCP delegation unavailable")
                if any(
                    encoding.lower() != "identity"
                    for encoding in response.headers.get_list(
                        "content-encoding"
                    )
                ):
                    reason = "delegation_rejected"
                    raise MCPUnavailable("MCP delegation unavailable")
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > 4096:
                        reason = "delegation_rejected"
                        raise MCPUnavailable("MCP delegation unavailable")
                    body.extend(chunk)

            reason = "delegation_response"
            grant = _Grant.model_validate_json(body)

            reason = "provider_transport"
            return await _call(grant, resource, endpoint, tool, arguments)
        except (
            MCPUnavailable,
            httpx.HTTPError,
            httpx2.HTTPError,
            ValueError,
            MCPError,
            ExceptionGroup,
        ) as error:
            if (
                isinstance(error, MCPUnavailable)
                and reason == "provider_transport"
            ):
                reason = "provider_result"
            span.set_attribute("mcp.failure.reason", reason)
            span.set_status(trace.StatusCode.ERROR)
            if isinstance(error, MCPUnavailable):
                raise
            raise MCPUnavailable("MCP transport unavailable") from None
