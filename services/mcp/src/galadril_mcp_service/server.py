"""Host separately authorized MCP namespaces through one supervised service."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import ssl
from collections.abc import AsyncGenerator, Callable, MutableMapping
from contextlib import AsyncExitStack, asynccontextmanager
from urllib.parse import urlsplit

import httpx
import uvicorn
from galadril_mcp_core.auth import GatewayVerifier, MCPAuth, OAuthVerifier
from galadril_mcp_core.authorization import ToolScopeRequired
from galadril_mcp_core.provider import Provider
from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_runtime.telemetry import telemetry
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.extension import Extension
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import (
    CallToolResult,
    Icon,
    InputRequiredResult,
    TextContent,
    ToolAnnotations,
)
from mcp.types import Tool as MCPTool
from opentelemetry import trace
from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    TypeAdapter,
    field_validator,
)
from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount
from starlette.types import ASGIApp, Receive, Send

from galadril_mcp_service.providers import workspace
from galadril_mcp_service.selection import Composition, Selection
from galadril_mcp_service.skills import PackagedSkills, workspace_skill

DOCUMENT_WORKFLOW = (
    "To produce a PDF, use document_templates to find and read the authorized "
    "template, then compile_document with document.source containing the actual "
    "requested text for the document_source_target returned by the template. "
    "Use document_case_status to check project fields and private profile readiness. "
    "Poll with document_job_status, then save with document_job and return its "
    "download link. Compiling and saving a PDF do not send or file anything."
)


class _ExternalOnly:
    """Never expose another provider's instructions or resources to a native grant."""

    def __init__(self, verifier: TokenVerifier) -> None:
        self.verifier = verifier

    async def verify_token(self, token: str) -> AccessToken | None:
        identity = await self.verifier.verify_token(token)
        if identity is None or identity.client_id == "galadril-pengolo":
            return None
        return identity


def _providers(selection: Composition) -> tuple[Provider, ...]:
    """Resolve reviewed references without accepting an import path from a request."""
    providers: list[Provider] = []
    if selection.plugins:
        registry = PluginRegistry.discover()
        for identifier, version in selection.plugins:
            extension = registry.mcp_provider(
                identifier, version, workspace=selection.workspace
            )
            if not isinstance(extension, Provider) or not extension.scopes:
                raise ValueError("Invalid installed MCP provider")
            if len(extension.scopes) > 32 or len(set(extension.scopes)) != len(
                extension.scopes
            ):
                raise ValueError("Invalid MCP provider scopes")
            MCPAuth.valid_scopes(extension.scopes)
            providers.append(extension)
    if selection.workspace:
        providers.append(
            Provider(
                register=workspace.register,
                instructions=DOCUMENT_WORKFLOW,
                skills=(workspace_skill(),),
                scopes=(
                    "workspace:use",
                    "documents:read",
                    "documents:write",
                    "data:read",
                ),
            )
        )
    return tuple(providers)


class NamespaceServer(MCPServer[None]):
    def __init__(
        self,
        composition: Composition,
        providers: tuple[Provider, ...],
        settings: MCPAuth,
        verifier: TokenVerifier,
        request_body_limit: int,
    ) -> None:
        skills = tuple(skill for item in providers for skill in item.skills)
        extensions: list[Extension] = [PackagedSkills(skills)]
        if composition.workspace:
            extensions.append(workspace.document_apps())
        super().__init__(
            "galadril"
            if composition.combined
            else (
                "workspace"
                if composition.workspace
                else composition.plugins[0][0]
            ),
            extensions=extensions,
            instructions="\n\n".join(item.instructions for item in providers),
            subscriptions=False,
            token_verifier=_ExternalOnly(verifier)
            if composition.combined
            else verifier,
            auth=AuthSettings(
                issuer_url=AnyHttpUrl(settings.issuer),
                resource_server_url=AnyHttpUrl(settings.resource),
                required_scopes=list(settings.scopes),
                validate_token_resource=True,
            ),
        )
        self._workspace = composition.workspace
        self._tool_scopes: dict[str, tuple[str, ...]] = {}
        self._registering: tuple[str, ...] | None = None
        self.supported_scopes = tuple(
            dict.fromkeys(
                (
                    *settings.scopes,
                    *(scope for item in providers for scope in item.scopes),
                )
            )
        )
        self._resource = urlsplit(settings.resource)
        self._required_scopes = settings.scopes
        self._request_body_limit = request_body_limit

    def install(self, item: Provider, http: httpx.AsyncClient) -> None:
        """Bind each tool to the contributing provider's complete scope requirement."""
        if self._registering is not None or not item.scopes:
            raise ValueError("Invalid MCP provider registration")
        self._registering = (
            () if item.register is workspace.register else item.scopes
        )
        try:
            item.register(self, http)
        finally:
            self._registering = None

    def add_tool(
        self,
        fn: Callable[..., object],
        name: str | None = None,
        title: str | None = None,
        description: str | None = None,
        annotations: ToolAnnotations | None = None,
        icons: list[Icon] | None = None,
        meta: dict[str, object] | None = None,
        structured_output: bool | None = None,
    ) -> None:
        """Reject shadowing before the SDK silently keeps the first tool."""
        key = name or fn.__name__
        if (
            self._registering is None
            or key in self._tool_scopes
            or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}", key)
            or (key == "invoke_tool" and self._registering)
        ):
            raise ValueError("Invalid or duplicate MCP tool")
        super().add_tool(
            fn,
            key,
            title,
            description,
            annotations,
            icons,
            meta,
            structured_output,
        )
        self._tool_scopes[key] = self._registering

    def _visible(self, name: str) -> bool:
        identity = get_access_token()
        native = (
            identity is not None and identity.client_id == "galadril-pengolo"
        )
        return name in self._tool_scopes and (
            not self._workspace or (name == "invoke_tool") == native
        )

    def _tool_input_schema(self, name: str) -> dict[str, object] | None:
        """Keep private tool schemas out of pre-dispatch validation diagnostics."""
        return super()._tool_input_schema(name) if self._visible(name) else None

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, JsonValue],
        context: Context[None, object] | None = None,
    ) -> CallToolResult | InputRequiredResult:
        """Let the client request additional consent for a verified caller."""
        identity = get_access_token()
        if identity is None or not self._visible(name):
            raise ToolError("Unknown tool")
        try:
            for scope in self._tool_scopes[name]:
                if scope not in identity.scopes:
                    raise ToolScopeRequired(scope)
            return await super().call_tool(name, arguments, context)
        except ToolError as failure:
            error = (
                failure
                if isinstance(failure, ToolScopeRequired)
                else failure.__cause__
            )
            if not isinstance(error, ToolScopeRequired):
                raise
            trace.get_current_span().add_event("mcp.tool.insufficient_scope")
            path = self._resource.path.rstrip("/")
            metadata = f"https://{self._resource.netloc}/.well-known/oauth-protected-resource{path}"
            scopes = " ".join(
                dict.fromkeys(
                    (
                        *self._required_scopes,
                        *self._tool_scopes[name],
                        error.scope,
                    )
                )
            )
            challenge = (
                f"Bearer resource_metadata={json.dumps(metadata)}, "
                'error="insufficient_scope", '
                'error_description="Additional Galadril permissions are required", '
                f"scope={json.dumps(scopes)}"
            )
            return CallToolResult(
                content=[TextContent(type="text", text=str(error))],
                is_error=True,
                _meta={"mcp/www_authenticate": [challenge]},
            )

    def namespace_app(self) -> Starlette:
        """Apply the same audience, host and size policy to both protocol versions."""
        return self.streamable_http_app(
            stateless_http=True,
            json_response=True,
            streamable_http_path=self._resource.path,
            max_request_body_size=self._request_body_limit,
            transport_security=TransportSecuritySettings(
                enable_dns_rebinding_protection=True,
                allowed_hosts=[self._resource.netloc],
                allowed_origins=["https://" + self._resource.netloc],
            ),
        )

    async def list_tools(self) -> list[MCPTool]:
        """Internal adapters are not part of the public workspace tool catalogue."""
        tools = await super().list_tools()
        return [tool for tool in tools if self._visible(tool.name)]


def create_server(
    settings: MCPAuth,
    http: httpx.AsyncClient,
    *,
    provider: Selection,
    verifier: TokenVerifier | None = None,
    request_body_limit: int = 65536,
) -> NamespaceServer:
    """Create an authenticated namespace from operator-owned provider configuration.

    Args:
        settings: Canonical issuer, resource, scopes and signing-key location.
        http: Shared fixed-policy client used by the installed provider.
        provider: Installed provider name, never taken from model arguments.
        verifier: Optional authority verifier for native delegated calls.
        request_body_limit: Maximum request body size in bytes.

    Returns:
        A stateless MCP server bound to the exact resource path and audience.

    Raises:
        ValueError: The provider or request body limit is unsupported.
    """
    composition = Composition.parse(provider)
    if composition.workspace and "workspace:use" not in settings.scopes:
        raise ValueError("Workspace requires workspace:use")
    if not 65536 <= request_body_limit <= 1024 * 1024:
        raise ValueError("Invalid MCP request body limit")
    providers = _providers(composition)
    server = NamespaceServer(
        composition,
        providers,
        settings,
        verifier or OAuthVerifier(settings, http),
        request_body_limit,
    )
    for item in reversed(providers):
        server.install(item, http)
    return server


class Namespace(BaseModel):
    """Operator configuration for one independently authorized MCP audience."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    provider: Selection
    capability_id: str = Field(pattern=r"^[a-z][a-z0-9_.-]{1,127}$")
    path: str = Field(pattern=r"^(?:/|/[a-z][a-z0-9_/-]{0,127}/mcp)$")
    scopes: tuple[str, ...] = Field(min_length=1, max_length=32)
    clients: tuple[str, ...] = Field(default=(), max_length=128)
    request_body_limit: int = Field(default=65536, ge=65536, le=1024 * 1024)

    @field_validator("provider")
    @classmethod
    def validate_provider(cls, selection: Selection) -> Selection:
        """Reject ambiguous selectors before opening an HTTP listener."""
        Composition.parse(selection)
        return selection


class Hub:
    """Dispatch the original path so each namespace retains its OAuth audience."""

    __slots__ = ("routes",)

    def __init__(self, routes: dict[str, ASGIApp]) -> None:
        self.routes = routes

    async def __call__(
        self, scope: MutableMapping[str, object], receive: Receive, send: Send
    ) -> None:
        path = scope.get("path")
        app = self.routes.get(path) if isinstance(path, str) else None
        if app is None:
            await Response(status_code=404)(scope, receive, send)
            return
        await app(scope, receive, send)


def client_tls_context() -> ssl.SSLContext:
    """Internal JWKS discovery needs workload trust without weakening public TLS verification."""
    context = ssl.create_default_context()
    authority = os.environ.get("MCP_TLS_CA_FILE")
    if authority:
        context.load_verify_locations(cafile=authority)
    return context


async def serve() -> None:
    """Keep namespace lifespans and their shared HTTP client under one supervisor."""
    origin = os.environ["MCP_PUBLIC_ORIGIN"].rstrip("/")
    namespaces = TypeAdapter(tuple[Namespace, ...]).validate_json(
        os.environ["MCP_NAMESPACES"]
    )
    if (
        not namespaces
        or len(namespaces) > 32
        or len({item.path for item in namespaces}) != len(namespaces)
    ):
        raise ValueError("MCP namespaces must be bounded and unique")
    async with httpx.AsyncClient(
        trust_env=False, verify=client_tls_context()
    ) as http:
        apps: list[Starlette] = []
        routes: dict[str, ASGIApp] = {}
        for namespace in namespaces:
            settings = MCPAuth(
                issuer=os.environ["MCP_OAUTH_ISSUER"],
                resource=origin + namespace.path,
                jwks_url=os.environ["MCP_JWKS_URL"],
                scopes=namespace.scopes,
                clients=namespace.clients,
            )
            if urlsplit(settings.resource).path != namespace.path:
                raise ValueError(
                    "MCP public origin must not prefix the namespace path"
                )

            verifier = GatewayVerifier(
                settings,
                http,
                os.environ["MCP_GATEWAY_TOOLS_URL"],
                namespace.capability_id,
            )
            server = create_server(
                settings,
                http,
                provider=namespace.provider,
                verifier=verifier,
                request_body_limit=namespace.request_body_limit,
            )
            app = server.namespace_app()
            apps.append(app)
            routes[namespace.path] = app
            metadata = "/.well-known/oauth-protected-resource"
            if namespace.path == "/":
                routes[metadata] = JSONResponse(
                    {
                        "resource": settings.resource,
                        "authorization_servers": [settings.issuer],
                        "scopes_supported": server.supported_scopes,
                        "bearer_methods_supported": ["header"],
                    },
                    headers={"Cache-Control": "no-store"},
                )
            else:
                routes[metadata + namespace.path] = app

        @asynccontextmanager
        async def lifespan(app: Starlette) -> AsyncGenerator[None, None]:
            async with AsyncExitStack() as stack:
                for application in apps:
                    await stack.enter_async_context(
                        application.router.lifespan_context(application)
                    )
                yield

        application = Starlette(
            routes=[Mount("/", app=Hub(routes))], lifespan=lifespan
        )
        process = uvicorn.Server(
            uvicorn.Config(
                application,
                host=os.environ.get("MCP_HOST", "127.0.0.1"),
                port=int(os.environ.get("MCP_PORT", "8097")),
                access_log=False,
                log_level="warning",
                proxy_headers=False,
            )
        )
        await process.serve()


def main() -> None:
    """Initialize OTLP before accepting requests or loading provider credentials."""
    for name in ("httpx", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)
    with telemetry("galadril-mcp"):
        asyncio.run(serve())


if __name__ == "__main__":
    main()
