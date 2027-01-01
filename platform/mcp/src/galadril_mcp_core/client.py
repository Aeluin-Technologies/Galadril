"""Exchange generation authority for a short-lived, single-resource MCP grant."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from enum import StrEnum
from functools import partial
from typing import Literal, TypeIs
from urllib.parse import urlsplit

import httpx
import httpx2
from mcp import Client, MCPError
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult, ListToolsResult, RequestParamsMeta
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

from galadril_mcp_core.auth import resolve_native_grant

_MAX_RESULT_SIZE = 262144
_MAX_PROVIDER_RESPONSE_BYTES = 1024 * 1024
_MAX_TOOLS = 64
_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


class _Cause(StrEnum):
    """Closed operational categories shared by discovery and tool invocation."""

    ACCESS = "access_denied"
    AUTH = "authentication"
    CATALOGUE = "catalogue_mismatch"
    CONNECTION = "connection"
    ENCODING = "unsupported_encoding"
    EXPIRED = "authority_expired"
    HTTP = "http_error"
    INVALID = "invalid_response"
    LIMIT = "response_too_large"
    MULTIPLE = "multiple_failures"
    PROTOCOL = "protocol"
    RATE = "rate_limited"
    REDIRECT = "redirect"
    TIMEOUT = "timeout"
    TRANSPORT = "transport"
    UNAVAILABLE = "unavailable"
    UNCONFIRMED = "unconfirmed"
    UPSTREAM = "upstream"


class MCPUnavailable(RuntimeError):
    """An MCP call failed without confirming any result."""

    def __init__(
        self,
        message: str = "MCP unavailable",
        *,
        kind: _Cause = _Cause.UNCONFIRMED,
        status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.stage = "unconfirmed"


def _http_cause(status: int) -> _Cause:
    match status:
        case 401:
            return _Cause.AUTH
        case 403:
            return _Cause.ACCESS
        case 408 | 504:
            return _Cause.TIMEOUT
        case 429:
            return _Cause.RATE
        case _ if 300 <= status < 400:
            return _Cause.REDIRECT
        case _ if 500 <= status < 600:
            return _Cause.UPSTREAM
        case _:
            return _Cause.HTTP


def _is_group(error: Exception) -> TypeIs[ExceptionGroup[Exception]]:
    """ExceptionGroup admits only Exception children, including nested groups."""
    return isinstance(error, ExceptionGroup)


def _failure_info(error: Exception) -> tuple[_Cause, int | None]:
    """Classify a failure without formatting exceptions, request URLs or responses."""
    if _is_group(error):
        causes = {_failure_info(child) for child in error.exceptions}
        return causes.pop() if len(causes) == 1 else (_Cause.MULTIPLE, None)
    if isinstance(error, MCPUnavailable):
        return error.kind, error.status
    if isinstance(error, (httpx.HTTPStatusError, httpx2.HTTPStatusError)):
        status = error.response.status_code
        return _http_cause(status), status
    if isinstance(
        error, (TimeoutError, httpx.TimeoutException, httpx2.TimeoutException)
    ):
        return _Cause.TIMEOUT, None
    if isinstance(error, (httpx.ConnectError, httpx2.ConnectError)):
        return _Cause.CONNECTION, None
    if isinstance(error, (MCPError, httpx.ProtocolError, httpx2.ProtocolError)):
        return _Cause.PROTOCOL, None
    if isinstance(error, (ValueError, RecursionError)):
        return _Cause.INVALID, None
    return _Cause.TRANSPORT, None


class McpToolContract(BaseModel):
    """A tool identity and schema approved by the host capability binding."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, hide_input_in_errors=True
    )
    name: str = Field(pattern=r"^[A-Za-z0-9._-]{1,128}$")
    description: str = Field(min_length=1, max_length=4096)
    input_schema: dict[str, JsonValue]
    output_schema: dict[str, JsonValue] | None = None

    @field_validator("input_schema")
    @classmethod
    def bounded_object_schema(
        cls, value: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        """Accept only bounded object schemas for MCP parameters."""
        if (
            value.get("type") != "object"
            or len(_canonical_schema(value)) > 16384
        ):
            raise ValueError("Invalid MCP tool schema")
        return value

    @field_validator("output_schema")
    @classmethod
    def bounded_output_schema(
        cls, value: dict[str, JsonValue] | None
    ) -> dict[str, JsonValue] | None:
        """Bound the operator-approved result schema before loading a provider."""
        if value is not None and len(_canonical_schema(value)) > 16384:
            raise ValueError("Invalid MCP output schema")
        return value


def _canonical_schema(schema: dict[str, JsonValue]) -> bytes:
    return json.dumps(
        schema, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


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
                raise MCPUnavailable(
                    "MCP result exceeds limit", kind=_Cause.LIMIT
                )
            value = _JSON_OBJECT.validate_json(texts[0], strict=True)

        if len(json.dumps(value, allow_nan=False)) > _MAX_RESULT_SIZE:
            raise MCPUnavailable("MCP result exceeds limit", kind=_Cause.LIMIT)
    except ValueError:
        raise MCPUnavailable(
            "MCP result is invalid", kind=_Cause.INVALID
        ) from None

    return value


class _BoundedProviderStream(httpx2.AsyncByteStream):
    def __init__(self, response: httpx2.Response) -> None:
        self._response = response

    async def __aiter__(self) -> AsyncIterator[bytes]:
        total = 0
        async for part in self._response.aiter_raw():
            total += len(part)
            if total > _MAX_PROVIDER_RESPONSE_BYTES:
                raise MCPUnavailable(
                    "MCP provider response exceeds limit", kind=_Cause.LIMIT
                )
            yield part

    async def aclose(self) -> None:
        await self._response.aclose()


class _ProviderTransport(httpx2.AsyncHTTPTransport):
    async def handle_async_request(
        self, request: httpx2.Request
    ) -> httpx2.Response:
        response = await super().handle_async_request(request)
        if response.is_redirect:
            await response.aclose()
            raise MCPUnavailable(
                "MCP provider changed its approved route", kind=_Cause.REDIRECT
            )
        if any(
            encoding.lower() != "identity"
            for encoding in response.headers.get_list("content-encoding")
        ):
            await response.aclose()
            raise MCPUnavailable(
                "MCP provider response encoding unavailable",
                kind=_Cause.ENCODING,
            )
        return httpx2.Response(
            response.status_code,
            headers=response.headers,
            stream=_BoundedProviderStream(response),
            extensions=response.extensions,
        )


@asynccontextmanager
async def _provider(
    grant: _Grant, resource: str, endpoint: str, *, bounded: bool = False
) -> AsyncGenerator[Client]:
    """Keep the attenuated token inside the transport, outside tool arguments."""
    connect = (
        partial(
            httpx2.AsyncClient, transport=_ProviderTransport(trust_env=False)
        )
        if bounded
        else httpx2.AsyncClient
    )
    async with connect(
        headers={
            "authorization": "Bearer " + grant.token.get_secret_value(),
            "host": urlsplit(resource).netloc,
            "accept-encoding": "identity",
        },
        timeout=40,
        trust_env=False,
    ) as transport:
        # MCP can collapse an HTTP denial into a protocol error during initialization.
        # Keep only the last status in this single, short-lived delegated session.
        denied: int | None = None

        async def observe(response: httpx2.Response) -> None:
            nonlocal denied
            denied = (
                response.status_code if response.status_code >= 400 else None
            )

        transport.event_hooks["response"].append(observe)
        try:
            async with Client(
                streamable_http_client(
                    endpoint,
                    http_client=transport,
                    terminate_on_close=False,
                    max_sse_event_size=_MAX_PROVIDER_RESPONSE_BYTES,
                ),
                read_timeout_seconds=40,
            ) as client:
                yield client
        except (MCPError, ExceptionGroup) as error:
            if (
                denied is not None
                and _failure_info(error)[0] == _Cause.PROTOCOL
            ):
                raise MCPUnavailable(
                    "MCP request rejected",
                    kind=_http_cause(denied),
                    status=denied,
                ) from None
            raise


async def _call_provider(
    client: Client, tool: str, arguments: dict[str, JsonValue]
) -> dict[str, JsonValue]:
    metadata: RequestParamsMeta = {}
    TraceContextTextMapPropagator().inject(metadata)
    result = await client.call_tool(tool, arguments, meta=metadata or None)
    return _public_result(result)


async def _call(
    grant: _Grant,
    resource: str,
    endpoint: str,
    tool: str,
    arguments: dict[str, JsonValue],
) -> dict[str, JsonValue]:
    async with _provider(grant, resource, endpoint) as client:
        return await _call_provider(client, tool, arguments)


async def _list_tools(client: Client) -> ListToolsResult:
    metadata: RequestParamsMeta = {}
    TraceContextTextMapPropagator().inject(metadata)
    return await client.list_tools(cache_mode="bypass", meta=metadata or None)


def _require_approved_tools(
    listing: ListToolsResult, approved_tools: tuple[McpToolContract, ...]
) -> None:
    if (
        listing.result_type != "complete"
        or listing.next_cursor is not None
        or len(listing.tools) > _MAX_TOOLS
    ):
        raise MCPUnavailable(
            "MCP provider catalogue exceeds limit", kind=_Cause.LIMIT
        )
    by_name = {item.name: item for item in listing.tools}
    if len(by_name) != len(listing.tools):
        raise MCPUnavailable(
            "MCP provider catalogue is ambiguous", kind=_Cause.CATALOGUE
        )
    for approved in approved_tools:
        candidate = by_name.get(approved.name)
        if candidate is None or _canonical_schema(
            _JSON_OBJECT.validate_python(candidate.input_schema, strict=True)
        ) != _canonical_schema(approved.input_schema):
            raise MCPUnavailable(
                "MCP provider input schema does not match approval",
                kind=_Cause.CATALOGUE,
            )

        output = candidate.output_schema
        expected = approved.output_schema
        if (output is None) != (expected is None) or (
            output is not None
            and expected is not None
            and _canonical_schema(
                _JSON_OBJECT.validate_python(output, strict=True)
            )
            != _canonical_schema(expected)
        ):
            raise MCPUnavailable(
                "MCP provider output schema does not match approval",
                kind=_Cause.CATALOGUE,
            )


async def delegated_tool_catalogue(
    http: httpx.AsyncClient,
    gateway: str,
    generation_capability: str,
    *,
    capability_id: str,
    resource: str,
    endpoint: str,
    approved_tools: tuple[McpToolContract, ...],
) -> tuple[McpToolContract, ...]:
    """Check that an authorized provider exposes the host-approved catalogue.

    The endpoint, audience and approved tools come from the trusted binding.
    Providers cannot change the approved schema, descriptions or tool names.
    The bounded catalogue is complete in one page.

    Raises:
        MCPUnavailable: The grant is unavailable or the catalogue differs.
    """
    if not 1 <= len(approved_tools) <= _MAX_TOOLS or len(
        {tool.name for tool in approved_tools}
    ) != len(approved_tools):
        raise MCPUnavailable("Invalid approved MCP catalogue")

    async def corroborate(grant: _Grant) -> tuple[McpToolContract, ...]:
        async with _provider(grant, resource, endpoint, bounded=True) as client:
            listing = await _list_tools(client)
        _require_approved_tools(listing, approved_tools)
        return approved_tools

    return await _delegated_request(
        http,
        gateway,
        generation_capability,
        capability_id=capability_id,
        resource=resource,
        span_name="mcp.client.discover",
        perform=corroborate,
    )


async def delegated_tool_call(
    http: httpx.AsyncClient,
    gateway: str,
    generation_capability: str,
    *,
    capability_id: str,
    resource: str,
    endpoint: str,
    approved_tool: McpToolContract,
    tool: str,
    arguments: dict[str, JsonValue],
) -> dict[str, JsonValue]:
    """Invoke only a host-approved tool after checking its exact live schema.

    The provider catalogue is checked in the session that executes the call.
    Reject mismatched or unapproved tools before issuing their operation.
    An unconfirmed call is never retried or sent through a second transport.

    Raises:
        MCPUnavailable: The grant, contract or execution could not be confirmed.
    """
    if tool != approved_tool.name:
        raise MCPUnavailable("MCP tool is not approved")

    async def invoke(grant: _Grant) -> dict[str, JsonValue]:
        result: dict[str, JsonValue] | None = None
        async with _provider(grant, resource, endpoint, bounded=True) as client:
            try:
                _require_approved_tools(
                    await _list_tools(client), (approved_tool,)
                )
            except MCPUnavailable as error:
                rejected = error
            else:
                result = await _call_provider(client, tool, arguments)
                rejected = None

        if rejected is not None:
            raise rejected
        if result is None:
            raise MCPUnavailable("MCP provider did not confirm a result")

        identity = await resolve_native_grant(
            http,
            gateway,
            grant.token.get_secret_value(),
            capability_id=capability_id,
            resource=resource,
        )
        if identity is None:
            raise MCPUnavailable(
                "MCP authority expired before result release",
                kind=_Cause.EXPIRED,
            )
        return result

    return await _delegated_request(
        http,
        gateway,
        generation_capability,
        capability_id=capability_id,
        resource=resource,
        span_name="mcp.client.approved_call",
        tool=tool,
        perform=invoke,
    )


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
    return await _delegated_request(
        http,
        gateway,
        generation_capability,
        capability_id=capability_id,
        resource=resource,
        span_name="mcp.client.call",
        tool=tool,
        perform=lambda grant: _call(grant, resource, endpoint, tool, arguments),
    )


async def _delegated_request[
    T: (dict[str, JsonValue], tuple[McpToolContract, ...])
](
    http: httpx.AsyncClient,
    gateway: str,
    generation_capability: str,
    *,
    capability_id: str,
    resource: str,
    span_name: str,
    perform: Callable[[_Grant], Awaitable[T]],
    tool: str | None = None,
) -> T:
    with trace.get_tracer("galadril.mcp").start_as_current_span(
        span_name,
        attributes={"mcp.id": capability_id},
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        if tool is not None:
            span.set_attribute("mcp.tool", tool)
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
                    raise MCPUnavailable(
                        "MCP delegation unavailable",
                        kind=_http_cause(response.status_code),
                        status=response.status_code,
                    )
                if any(
                    encoding.lower() != "identity"
                    for encoding in response.headers.get_list(
                        "content-encoding"
                    )
                ):
                    reason = "delegation_rejected"
                    raise MCPUnavailable(
                        "MCP delegation unavailable", kind=_Cause.ENCODING
                    )
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > 4096:
                        reason = "delegation_rejected"
                        raise MCPUnavailable(
                            "MCP delegation unavailable", kind=_Cause.LIMIT
                        )
                    body.extend(chunk)

            reason = "delegation_response"
            grant = _Grant.model_validate_json(body)

            reason = "provider_transport"
            result = await perform(grant)
            if isinstance(result, dict):
                outcome = result.get("status")
                if isinstance(outcome, str) and outcome in (
                    _Cause.UNAVAILABLE,
                    _Cause.RATE,
                ):
                    span.set_attribute("mcp.failure.reason", "provider_result")
                    span.set_attribute("error.type", _Cause(outcome).value)
                    span.set_status(trace.StatusCode.ERROR)
            return result
        except (
            MCPUnavailable,
            httpx.HTTPError,
            httpx2.HTTPError,
            ValueError,
            MCPError,
            RecursionError,
            TimeoutError,
            ExceptionGroup,
        ) as error:
            if (
                isinstance(error, MCPUnavailable)
                and reason == "provider_transport"
                and error.status is None
            ):
                reason = "provider_result"
            kind, status = _failure_info(error)
            span.set_attribute("mcp.failure.reason", reason)
            span.set_attribute("error.type", kind.value)
            if status is not None and 100 <= status <= 599:
                span.set_attribute("mcp.failure.http_status", status)
            span.set_status(trace.StatusCode.ERROR)
            if isinstance(error, MCPUnavailable):
                error.stage = reason
                raise
            failure = MCPUnavailable(
                "MCP transport unavailable", kind=kind, status=status
            )
            failure.stage = reason
            raise failure from None
