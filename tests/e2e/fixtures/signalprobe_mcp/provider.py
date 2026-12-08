"""Independent Signalprobe MCP workload for the authenticated E2E scenario."""

from __future__ import annotations

import os
import ssl
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import uvicorn
from galadril_mcp_core.auth import GatewayVerifier, MCPAuth
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl, BaseModel, ConfigDict
from signalprobe_contract import CAPABILITY_ID, PATH, SCOPE
from starlette.applications import Starlette


class Count(BaseModel):
    """The provider discloses a word count and no host context."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    words: int


def count_signals(text: str) -> Count:
    """Count words separated by whitespace in the authorized input."""
    return Count(words=len(text.split()))


def register_tools(server: MCPServer[None]) -> None:
    """Use identical tool schemas for deployment inventory and live serving."""
    server.tool()(count_signals)


def provider(
    http: httpx.AsyncClient, authority: MCPAuth, gateway: str
) -> Starlette:
    """Serve the only tool under Gateway's live resource-scoped verifier."""
    audience = AnyHttpUrl(authority.resource)
    if audience.path != PATH or audience.host is None:
        raise ValueError("Invalid Signalprobe resource")
    host = audience.host
    if audience.port is not None and audience.port != 443:
        host = f"{host}:{audience.port}"
    server = MCPServer[None](
        "Signalprobe",
        token_verifier=GatewayVerifier(authority, http, gateway, CAPABILITY_ID),
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(authority.issuer),
            resource_server_url=audience,
            required_scopes=[SCOPE],
            validate_token_resource=True,
        ),
    )
    register_tools(server)
    return server.streamable_http_app(
        stateless_http=True,
        json_response=True,
        streamable_http_path=PATH,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[host],
            allowed_origins=[f"https://{host}"],
        ),
    )


def main() -> None:
    """Start HTTPS with a fixture trust root and no static provider bearer."""
    authority = MCPAuth(
        issuer=os.environ["SIGNALPROBE_ISSUER"],
        resource=os.environ["SIGNALPROBE_AUDIENCE"],
        jwks_url=os.environ["SIGNALPROBE_JWKS_URL"],
        scopes=(SCOPE,),
    )
    gateway_context = ssl.create_default_context(
        cafile=os.environ.get("SIGNALPROBE_GATEWAY_CA")
    )
    http = httpx.AsyncClient(verify=gateway_context, trust_env=False)
    app = provider(http, authority, os.environ["SIGNALPROBE_GATEWAY_TOOLS_URL"])
    lifecycle = app.router.lifespan_context

    @asynccontextmanager
    async def close_provider(application: Starlette) -> AsyncIterator[None]:
        async with http, lifecycle(application):
            yield

    app.router.lifespan_context = close_provider
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8443,
        ssl_certfile=os.environ["SIGNALPROBE_TLS_CERTIFICATE"],
        ssl_keyfile=os.environ["SIGNALPROBE_TLS_KEY"],
        access_log=False,
    )


if __name__ == "__main__":
    main()
