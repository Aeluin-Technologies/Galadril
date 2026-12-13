"""One external audience can combine pinned providers without sharing grants."""

import os
import unittest
from unittest.mock import patch

import httpx
from galadril_mcp_core.auth import MCPAuth
from galadril_mcp_core.provider import Provider
from galadril_mcp_service.server import Namespace, create_server
from galadril_plugin_runtime import PluginRegistry
from mcp.server.auth.provider import AccessToken
from mcp.server.mcpserver import MCPServer
from pydantic import ValidationError

_RESEARCH = "recours_contentieux_administratif.mcp.research@0.4.0"
_INDEX = "example.mcp.index@1.2.0+build"
_SELECTION = ("workspace", _RESEARCH, _INDEX)
_RESOURCE = "https://mcp.example/"


class _Verifier:
    async def verify_token(self, token: str) -> AccessToken | None:
        scopes = ["workspace:use"]
        if token in ("reader", "partial"):
            scopes.append("index:read")
        if token == "reader":
            scopes.append("index:lookup")
        if token == "research":
            scopes.append("legal:read")
        return AccessToken(
            token=token,
            client_id="galadril-pengolo" if token == "native" else "example",
            subject="person",
            resource=_RESOURCE,
            scopes=scopes,
        )


class MultiProviderTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.settings = MCPAuth(
            issuer="https://issuer.example/",
            resource=_RESOURCE,
            jwks_url="https://issuer.example/keys",
            scopes=("workspace:use",),
        )
        self.calls: list[str] = []
        self.tool_name = "index_lookup"
        self.registry = PluginRegistry.discover()
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "MCP_WORKSPACE_GATEWAY_URL": "http://gateway/internal/mcp/tools",
                    "MCP_DOWNLOAD_ORIGIN": "https://galadril.example",
                },
            )
        )
        self.enterContext(
            patch.object(PluginRegistry, "discover", return_value=self)
        )

    def mcp_provider(
        self, identifier: str, version: str, *, workspace: bool
    ) -> object:
        if f"{identifier}@{version}" != _INDEX:
            return self.registry.mcp_provider(
                identifier, version, workspace=workspace
            )

        def register(server: MCPServer[None], http: httpx.AsyncClient) -> None:
            @server.tool(name=self.tool_name)
            async def lookup() -> str:
                self.calls.append("lookup")
                return "index result"

        return Provider(
            register, "Index instructions", (), ("index:read", "index:lookup")
        )

    def test_invalid_selection(self) -> None:
        for providers in (
            (),
            ("workspace", "workspace"),
            (_INDEX, "workspace"),
            (_INDEX, _INDEX),
            (_INDEX, "example.mcp.index@2"),
            ("workspace+" + _RESEARCH, _INDEX),
            (_INDEX, "invalid"),
            tuple(f"example.mcp.t{i}@1" for i in range(17)),
        ):
            with (
                self.subTest(providers=providers),
                self.assertRaises(ValidationError),
            ):
                Namespace.model_validate(
                    {
                        "provider": list(providers),
                        "capability_id": "example.mcp",
                        "path": "/",
                        "scopes": ["workspace:use"],
                    }
                )

    async def test_tool_collisions_fail_at_startup(self) -> None:
        async with httpx.AsyncClient() as http:
            for name in ("invoke_tool", "compile_document", "search_decisions"):
                self.tool_name = name
                with (
                    self.subTest(name=name),
                    self.assertRaisesRegex(ValueError, "tool"),
                ):
                    create_server(self.settings, http, provider=_SELECTION)

    async def test_plugin_only_composition_does_not_add_workspace(self) -> None:
        async with httpx.AsyncClient() as http:
            settings = self.settings.model_copy(
                update={"scopes": ("legal:read",)}
            )
            server = create_server(settings, http, provider=(_INDEX, _RESEARCH))
            names = {tool.name for tool in await server.list_tools()}
            self.assertIn("index_lookup", names)
            self.assertIn("search_decisions", names)
            self.assertNotIn("invoke_tool", names)
            self.assertNotIn("compile_document", names)
            with self.assertRaisesRegex(ValueError, "workspace:use"):
                create_server(settings, http, provider=_SELECTION)

    async def test_external_catalog_and_provider_scopes(self) -> None:
        namespace = Namespace.model_validate(
            {
                "provider": list(_SELECTION),
                "capability_id": "core.mcp.workspace",
                "path": "/",
                "scopes": ["workspace:use"],
            }
        )
        async with httpx.AsyncClient() as http:
            server = create_server(
                self.settings,
                http,
                provider=namespace.provider,
                verifier=_Verifier(),
            )
            app = server.namespace_app()
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url=_RESOURCE,
                    headers={"accept": "application/json, text/event-stream"},
                ) as client,
            ):

                async def request(token: str, name: str = "") -> httpx.Response:
                    return await client.post(
                        "/",
                        headers={"authorization": "Bearer " + token},
                        json={
                            "jsonrpc": "2.0",
                            "id": 1,
                            "method": "tools/call" if name else "tools/list",
                            "params": {"name": name, "arguments": {}}
                            if name
                            else {},
                        },
                    )

                tools = await request("reader")
                self.assertEqual(tools.status_code, 200)
                for name in (
                    "index_lookup",
                    "compile_document",
                    "search_decisions",
                ):
                    self.assertIn(name, tools.text)
                self.assertNotIn("invoke_tool", tools.text)
                self.assertNotIn(_INDEX, tools.text)
                self.assertEqual((await request("native")).status_code, 401)
                self.assertEqual(
                    (await request("native", "index_lookup")).status_code, 401
                )
                for token in ("base", "research", "partial"):
                    denied = await request(token, "index_lookup")
                    self.assertIn(
                        "workspace:use index:read index:lookup", denied.text
                    )
                    self.assertNotIn("legal:read", denied.text)
                self.assertEqual(self.calls, [])
                success = await request("reader", "index_lookup")
                self.assertIn("index result", success.text)
                self.assertEqual(self.calls, ["lookup"])
                internal = await request("reader", "invoke_tool")
                self.assertNotIn("request", internal.text)
                self.assertIn("isError", internal.text)


if __name__ == "__main__":
    unittest.main()
