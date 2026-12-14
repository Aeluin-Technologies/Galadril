"""MCP authentication applies to discovery as well as tool execution."""

import json
import os
import ssl
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import httpx2
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from galadril_mcp_core.auth import MCPAuth
from galadril_mcp_core.client import (
    MCPUnavailable,
    delegated_call,
)
from galadril_mcp_core.provider import Provider
from galadril_mcp_service.server import create_server, serve
from mcp.server.auth.provider import AccessToken
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent
from pydantic import JsonValue, SecretStr, TypeAdapter
from starlette.applications import Starlette
from uvicorn import Config

from plugins.tests.json_assertions import json_at

_OBJECT = TypeAdapter(dict[str, JsonValue])
_OBJECTS = TypeAdapter(list[dict[str, JsonValue]])
_TEXT = TypeAdapter(str)
_TEXTS = TypeAdapter(list[str])


def _result(response: httpx.Response) -> dict[str, JsonValue]:
    """Require a successful HTTP response and a JSON-RPC result object."""
    response.raise_for_status()
    payload = _OBJECT.validate_json(response.content, strict=True)
    return _OBJECT.validate_python(payload["result"], strict=True)


class _Verifier:
    def __init__(
        self, token: str = "fixture-token", *, unified: bool = False
    ) -> None:
        self.token = token
        self.resource = (
            "https://mcp.example/" if unified else "https://mcp.example/law/mcp"
        )
        self.scopes = (
            ["workspace:use", "legal:read", "documents:read", "documents:write"]
            if unified
            else ["legal:read"]
        )

    async def verify_token(self, token: str) -> AccessToken | None:
        return (
            AccessToken(
                token=token,
                client_id="fixture",
                scopes=self.scopes,
                resource=self.resource,
            )
            if token == self.token
            else None
        )


class LawMCPTest(unittest.IsolatedAsyncioTestCase):
    def test_provider_owns_the_adapted_research_procedures_and_license(
        self,
    ) -> None:
        from galadril_plugins.recours_contentieux_administratif.mcp_provider import (
            legal_root,
            research_skills,
        )

        skills = {
            skill.name: dict(skill.resources) for skill in research_skills()
        }
        merged = skills["galadril-legal-research"]
        self.assertEqual(
            merged["references/librejustice/LICENSE.md"].read_bytes(),
            legal_root().joinpath("LICENSE.md").read_bytes(),
        )
        for name, reference in (
            ("recherche-jurisprudence", "procedures.md"),
            ("recherche-normes", "traps.md"),
        ):
            procedure = f"references/{name}/procedure.md"
            self.assertIn(
                procedure, merged["SKILL.md"].read_text(encoding="utf-8")
            )
            self.assertEqual(
                merged[procedure].read_bytes(),
                skills[name]["SKILL.md"].read_bytes(),
            )
            self.assertEqual(
                merged[
                    f"references/{name}/references/{reference}"
                ].read_bytes(),
                skills[name][f"references/{reference}"].read_bytes(),
            )

    async def test_librejustice_keeps_both_sides_and_the_full_research_evidence(
        self,
    ) -> None:
        evidence = {
            "url": "https://librejustice.fr/decision/ce/case-id",
            "text": "Vu la procédure. Considérant les motifs. DÉCIDE : rejet.",
            "case_chronology": [{"solution": "REJET"}],
        }
        official_id = "CETATEXT000025041089"
        passage = "Considérant les motifs."
        source = {
            "provider": "legifrance",
            "operation": "consult",
            "id": official_id,
            "data": {
                "text": {
                    "id": official_id,
                    "juridiction": "Conseil d'État",
                    "num": "123456",
                    "dateTexte": "2025-12-10",
                    "texte": evidence["text"],
                }
            },
        }
        template_id, version, project, job = (
            "a" * 32,
            "b" * 64,
            "c" * 32,
            "d" * 64,
        )
        document_ops: list[str] = []
        requests: list[httpx.Request] = []

        def libre(request: httpx.Request) -> httpx.Response:
            if request.url.host == "gateway.example":
                self.assertEqual(
                    request.headers["authorization"], "Bearer fixture-token"
                )
                payload = _OBJECT.validate_json(request.content, strict=True)
                self.assertEqual(payload["project_id"], project)
                args = _OBJECT.validate_python(
                    json_at(payload, "request", "request"), strict=True
                )
                operation = _TEXT.validate_python(
                    json_at(payload, "request", "operation"), strict=True
                )
                document_ops.append(operation)
                if operation == "document_templates":
                    return httpx.Response(
                        200, json={"document_source_target": "requete.tex"}
                    )
                if operation == "compile_document":
                    self.assertEqual(args["template_id"], template_id)
                    self.assertEqual(args["version"], version)
                    self.assertIn(
                        passage,
                        _TEXT.validate_python(
                            json_at(args, "document", "source"), strict=True
                        ),
                    )
                    return httpx.Response(
                        200, json={"job_id": job, "status": "queued"}
                    )
                self.assertEqual(operation, "document_job")
                self.assertEqual(args["job_id"], job)
                if args["action"] == "status":
                    return httpx.Response(
                        200, json={"job_id": job, "status": "completed"}
                    )
                self.assertEqual(args["action"], "save")
                return httpx.Response(
                    200, json={"file": {"id": "e" * 32, "name": "recours.pdf"}}
                )
            requests.append(request)
            self.assertEqual(request.url.host, "librejustice.fr")
            self.assertEqual(
                request.headers["Authorization"], "Bearer ljk_fixture"
            )
            if request.url.path == "/api/search":
                return httpx.Response(
                    200,
                    json={
                        "hits": [{"url": evidence["url"]}],
                        "facets": {"date_lecture_year": {"2026": 2}},
                        "total": 21,
                    },
                )
            if request.url.path == "/api/decision/case-id":
                return httpx.Response(200, json=evidence)
            if request.url.path == "/api/norm/BOI-BIC-PROV-50/130":
                return httpx.Response(200, json={"text": "Paragraphe fiscal"})
            self.assertEqual(request.url.path, "/api/norm/fr/code-civil/47")
            self.assertEqual(request.url.params["as_of"], "2020-02-29")
            return httpx.Response(200, json={"text": "Version historique"})

        with (
            patch.dict(
                os.environ,
                {
                    "LIBREJUSTICE_API_KEY": "ljk_fixture",
                    "LIBREJUSTICE_API_KEY_FILE": "",
                    "MCP_WORKSPACE_GATEWAY_URL": "https://gateway.example/tools",
                    "MCP_DOWNLOAD_ORIGIN": "https://galadril.example",
                },
            ),
            patch(
                "galadril_plugins.recours_contentieux_administratif.research.piste.PisteCredentials.load"
            ),
            patch(
                "galadril_plugins.recours_contentieux_administratif.research.piste.PisteClient.decision",
                return_value=source,
            ),
        ):
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(libre)
            ) as outgoing:
                server = create_server(
                    MCPAuth(
                        issuer="https://auth.example/",
                        resource="https://mcp.example/",
                        jwks_url="https://auth.example/jwks",
                        scopes=("workspace:use",),
                    ),
                    outgoing,
                    provider=(
                        "workspace",
                        "recours_contentieux_administratif.mcp.research@0.4.0",
                    ),
                    verifier=_Verifier(unified=True),
                )
                app = server.namespace_app()
                async with (
                    app.router.lifespan_context(app),
                    httpx.AsyncClient(
                        transport=httpx.ASGITransport(app),
                        base_url="https://mcp.example",
                        headers={
                            "authorization": "Bearer fixture-token",
                            "accept": "application/json, text/event-stream",
                        },
                    ) as client,
                ):

                    async def call(
                        name: str, arguments: dict[str, object]
                    ) -> dict[str, JsonValue]:
                        response = await client.post(
                            "/",
                            json={
                                "jsonrpc": "2.0",
                                "id": 1,
                                "method": "tools/call",
                                "params": {
                                    "name": name,
                                    "arguments": arguments,
                                },
                            },
                        )
                        return _result(response)

                    for outcomes in (
                        ["ANNULATION", "SATISFACTION_PARTIELLE"],
                        ["REJET"],
                    ):
                        result = await call(
                            "search_decisions",
                            {
                                "request": {
                                    "query": "vice de procédure",
                                    "seat": ["FR.CE"],
                                    "solution": outcomes,
                                    "sort": "date_desc",
                                    "date_from": "2026-01-01",
                                },
                            },
                        )
                        data = result["structuredContent"]
                        self.assertEqual(json_at(data, "total"), 21)
                        self.assertEqual(
                            json_at(
                                data, "facets", "date_lecture_year", "2026"
                            ),
                            2,
                        )
                        self.assertEqual(
                            requests[-1].url.params.get_list("solution"),
                            outcomes,
                        )
                        self.assertEqual(
                            requests[-1].url.params["seat"], "FR.CE"
                        )
                        self.assertEqual(
                            requests[-1].url.params["sort"], "date_desc"
                        )
                    result = await call(
                        "get_decision", {"url": evidence["url"]}
                    )
                    self.assertEqual(
                        json_at(result, "structuredContent", "case_chronology"),
                        evidence["case_chronology"],
                    )
                    self.assertEqual(
                        json_at(result, "structuredContent", "text"),
                        evidence["text"],
                    )
                    result = await call(
                        "get_norm",
                        {
                            "request": {
                                "url": "https://librejustice.fr/norm/fr/code-civil/47",
                                "as_of": "2020-02-29",
                            }
                        },
                    )
                    self.assertEqual(
                        json_at(result, "structuredContent", "text"),
                        "Version historique",
                    )
                    result = await call(
                        "get_norm",
                        {
                            "request": {
                                "text_id": "BOI-BIC-PROV-50",
                                "article": "130",
                            }
                        },
                    )
                    self.assertEqual(
                        json_at(result, "structuredContent", "text"),
                        "Paragraphe fiscal",
                    )
                    result = await call(
                        "verify_citation",
                        {
                            "citation": {
                                "provider": "legifrance",
                                "identifier": official_id,
                                "court": "Conseil d'État",
                                "number": "123456",
                                "date": "2025-12-10",
                                "passage": passage,
                            }
                        },
                    )
                    verification = result["structuredContent"]
                    self.assertIs(
                        json_at(verification, "identity_verified"), True
                    )
                    self.assertIs(
                        json_at(verification, "passage_verified"), True
                    )
                    self.assertIs(
                        json_at(verification, "applicability_verified"), False
                    )
                    result = await call(
                        "document_templates",
                        {
                            "project_id": project,
                            "request": {
                                "action": "read",
                                "template_id": template_id,
                                "version": version,
                            },
                        },
                    )
                    self.assertEqual(
                        json_at(
                            result,
                            "structuredContent",
                            "document_source_target",
                        ),
                        "requete.tex",
                    )
                    result = await call(
                        "compile_document",
                        {
                            "project_id": project,
                            "request": {
                                "template_id": template_id,
                                "version": version,
                                "idempotency_key": "265953a8-690d-4d19-9816-7097cfd320e6",
                                "document": {"source": passage},
                            },
                        },
                    )
                    self.assertEqual(
                        json_at(result, "structuredContent", "job_id"), job
                    )
                    result = await call(
                        "document_job_status",
                        {"project_id": project, "job_id": job},
                    )
                    self.assertEqual(
                        json_at(result, "structuredContent", "status"),
                        "completed",
                    )
                    result = await call(
                        "document_job",
                        {
                            "project_id": project,
                            "request": {
                                "action": "save",
                                "job_id": job,
                                "name": "recours.pdf",
                            },
                        },
                    )
                    self.assertIn(
                        "resource_link",
                        {
                            _TEXT.validate_python(block["type"], strict=True)
                            for block in _OBJECTS.validate_python(
                                result["content"], strict=True
                            )
                        },
                    )
                    self.assertEqual(
                        document_ops,
                        [
                            "document_templates",
                            "compile_document",
                            "document_job",
                            "document_job",
                        ],
                    )
                    before = len(requests)
                    for url in (
                        "https://other.example/decision/ce/a",
                        "https://librejustice.fr/decision/ce/%2e%2e",
                    ):
                        result = await call("get_decision", {"url": url})
                        self.assertIs(result["isError"], True)
                    self.assertEqual(len(requests), before)

    async def test_federated_search_runs_both_providers_and_deduplicates(
        self,
    ) -> None:
        import asyncio

        official_started = asyncio.Event()
        libre_started = asyncio.Event()
        overlap = "CETATEXT000025041089"

        async def piste(*args: object, **kwargs: object) -> dict[str, object]:
            official_started.set()
            await asyncio.wait_for(libre_started.wait(), 2)
            return {
                "provider": "legifrance",
                "data": {
                    "results": [
                        {"id": overlap},
                        *({"id": f"CETATEXT{i:012d}"} for i in range(1, 9)),
                    ]
                },
            }

        async def libre(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.host, "librejustice.fr")
            self.assertEqual(request.url.path, "/api/search")
            self.assertEqual(request.url.params.get("ai_rerank"), "true")
            self.assertEqual(
                request.headers["Authorization"], "Bearer ljk_fixture"
            )
            libre_started.set()
            await asyncio.wait_for(official_started.wait(), 2)
            return httpx.Response(
                200,
                json={
                    "hits": [
                        {
                            "title": "Duplicate",
                            "url": "/decision/ce/a",
                            "official_url": f"https://www.legifrance.gouv.fr/ceta/id/{overlap}",
                        },
                        *(
                            {"title": str(i), "url": f"/decision/ce/{i}"}
                            for i in range(1, 9)
                        ),
                    ]
                },
            )

        with (
            tempfile.TemporaryDirectory() as secrets,
            patch.dict(
                os.environ,
                {
                    "LIBREJUSTICE_API_KEY_FILE": str(
                        Path(secrets) / "librejustice-key"
                    ),
                    "LIBREJUSTICE_API_KEY": "",
                    "MCP_CREDENTIALS_DIR": secrets,
                },
            ),
            patch(
                "galadril_plugins.recours_contentieux_administratif.research.piste.PisteCredentials.load"
            ),
            patch(
                "galadril_plugins.recours_contentieux_administratif.research.piste.PisteClient.search",
                side_effect=piste,
            ),
        ):
            credential = Path(secrets) / "librejustice-key"
            credential.write_text("ljk_fixture\n")
            credential.chmod(0o600)
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(libre)
            ) as outgoing:
                server = create_server(
                    MCPAuth(
                        issuer="https://auth.example/",
                        resource="https://mcp.example/law/mcp",
                        jwks_url="https://auth.example/jwks",
                        scopes=("legal:read",),
                    ),
                    outgoing,
                    provider="recours_contentieux_administratif.mcp.research@0.4.0",
                    verifier=_Verifier(),
                )
                app = server.namespace_app()
                async with (
                    app.router.lifespan_context(app),
                    httpx.AsyncClient(
                        transport=httpx.ASGITransport(app),
                        base_url="https://mcp.example",
                        headers={
                            "authorization": "Bearer fixture-token",
                            "accept": "application/json, text/event-stream",
                        },
                    ) as client,
                ):
                    response = await client.post(
                        "/law/mcp",
                        json={
                            "jsonrpc": "2.0",
                            "id": 1,
                            "method": "tools/call",
                            "params": {
                                "name": "search",
                                "arguments": {"query": "vice de procédure"},
                            },
                        },
                    )
        result = _OBJECT.validate_python(
            _result(response)["structuredContent"], strict=True
        )
        self.assertEqual(
            len(
                _OBJECTS.validate_python(
                    json_at(result, "data", "results"), strict=True
                )
            ),
            5,
        )
        self.assertEqual(
            len(
                _OBJECTS.validate_python(
                    json_at(result, "librejustice", "hits"), strict=True
                )
            ),
            5,
        )
        self.assertEqual(
            json_at(result, "librejustice", "hits", 0, "title"), "1"
        )
        self.assertEqual(
            json_at(result, "librejustice", "duplicates"), [overlap]
        )
        self.assertIs(result["citation_verified"], False)

    async def test_citation_verification_consults_only_legifrance(self) -> None:
        identifier = "CETATEXT000025041089"
        citation = {
            "provider": "judilibre",
            "identifier": identifier,
            "number": "335033",
            "court": "Conseil d'État",
            "date": "2011-12-23",
            "passage": "garantie",
        }
        record = {
            "operation": "consult",
            "provider": "legifrance",
            "id": identifier,
            "data": {
                "text": {
                    "id": identifier,
                    "num": "335033",
                    "juridiction": "Conseil d'État",
                    "dateTexte": "2011-12-23",
                    "texte": "Texte de la garantie.",
                }
            },
        }
        with (
            patch(
                "galadril_plugins.recours_contentieux_administratif.research.piste.PisteCredentials.load"
            ),
            patch(
                "galadril_plugins.recours_contentieux_administratif.research.piste.PisteClient.decision",
                return_value=record,
            ) as decision,
        ):
            async with httpx.AsyncClient() as outgoing:
                server = create_server(
                    MCPAuth(
                        issuer="https://auth.example/",
                        resource="https://mcp.example/law/mcp",
                        jwks_url="https://auth.example/jwks",
                        scopes=("legal:read",),
                    ),
                    outgoing,
                    provider="recours_contentieux_administratif.mcp.research@0.4.0",
                    verifier=_Verifier(),
                )
                app = server.namespace_app()
                async with (
                    app.router.lifespan_context(app),
                    httpx.AsyncClient(
                        transport=httpx.ASGITransport(app),
                        base_url="https://mcp.example",
                        headers={
                            "authorization": "Bearer fixture-token",
                            "accept": "application/json, text/event-stream",
                        },
                    ) as client,
                ):
                    for provider in ("judilibre", "legifrance"):
                        citation["provider"] = provider
                        response = await client.post(
                            "/law/mcp",
                            json={
                                "jsonrpc": "2.0",
                                "id": provider,
                                "method": "tools/call",
                                "params": {
                                    "name": "verify_citation",
                                    "arguments": {"citation": citation},
                                },
                            },
                        )
                        result = _OBJECT.validate_python(
                            _result(response)["structuredContent"], strict=True
                        )
                        if provider == "judilibre":
                            self.assertEqual(result["status"], "unverified")
                            decision.assert_not_awaited()
                        else:
                            self.assertIs(result["passage_verified"], True)
                            decision.assert_awaited_once_with(
                                provider, identifier
                            )

    async def test_disabled_legal_provider_is_a_normal_result_and_can_be_enabled_later(
        self,
    ) -> None:
        from galadril_plugins.recours_contentieux_administratif.research.piste_api import (
            PisteCredentials,
            PisteUnavailable,
        )

        async def reject_network(request: httpx.Request) -> httpx.Response:
            self.fail(
                "An unconfigured legal provider must not call external services"
            )

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(reject_network)
        ) as outgoing:
            server = create_server(
                MCPAuth(
                    issuer="https://auth.example/",
                    resource="https://mcp.example/law/mcp",
                    jwks_url="https://auth.example/jwks",
                    scopes=("legal:read",),
                ),
                outgoing,
                provider="recours_contentieux_administratif.mcp.research@0.4.0",
                verifier=_Verifier(),
            )
            app = server.namespace_app()
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app),
                    base_url="https://mcp.example",
                    headers={
                        "authorization": "Bearer fixture-token",
                        "accept": "application/json, text/event-stream",
                    },
                ) as http:
                    with patch(
                        "galadril_plugins.recours_contentieux_administratif.research.piste.PisteCredentials.load",
                        side_effect=PisteUnavailable(
                            "PRIVATE_CONFIGURATION_DETAIL"
                        ),
                    ):
                        for name, arguments in (
                            ("search", {"query": "vice de procédure"}),
                            ("fetch", {"identifier": "CETATEXT000025041089"}),
                            (
                                "verify_citation",
                                {
                                    "citation": {
                                        "provider": "legifrance",
                                        "identifier": "CETATEXT000025041089",
                                        "number": "335033",
                                        "court": "Conseil d'État",
                                        "date": "2011-12-23",
                                        "passage": "garantie",
                                    }
                                },
                            ),
                        ):
                            response = await http.post(
                                "/law/mcp",
                                json={
                                    "jsonrpc": "2.0",
                                    "id": name,
                                    "method": "tools/call",
                                    "params": {
                                        "name": name,
                                        "arguments": arguments,
                                    },
                                },
                            )
                            self.assertEqual(response.status_code, 200)
                            result = _result(response)
                            self.assertIs(result.get("isError", False), False)
                            self.assertEqual(
                                json_at(result, "structuredContent", "status"),
                                "unavailable",
                            )
                            self.assertNotIn(
                                "PRIVATE_CONFIGURATION_DETAIL", response.text
                            )
                    with (
                        patch(
                            "galadril_plugins.recours_contentieux_administratif.research.piste.PisteCredentials.load",
                            return_value=PisteCredentials(
                                client_id=SecretStr("fixture"),
                                client_secret=SecretStr("fixture-secret"),
                            ),
                        ),
                        patch(
                            "galadril_plugins.recours_contentieux_administratif.research.piste.PisteClient.search",
                            new_callable=AsyncMock,
                            return_value={"items": []},
                        ) as search,
                    ):
                        response = await http.post(
                            "/law/mcp",
                            json={
                                "jsonrpc": "2.0",
                                "id": "enabled",
                                "method": "tools/call",
                                "params": {
                                    "name": "search",
                                    "arguments": {"query": "vice de procédure"},
                                },
                            },
                        )
                        self.assertFalse(
                            _result(response).get("isError", False)
                        )
                        self.assertEqual(
                            json_at(
                                _result(response), "structuredContent", "items"
                            ),
                            [],
                        )
                        search.assert_awaited_once()
                    for tool, arguments in (
                        ("search", {"query": "vice de procédure"}),
                        ("fetch", {"identifier": "fixture-decision"}),
                    ):
                        response = await http.post(
                            "/law/mcp",
                            json={
                                "jsonrpc": "2.0",
                                "id": tool,
                                "method": "tools/call",
                                "params": {
                                    "name": tool,
                                    "arguments": {
                                        "provider": "judilibre",
                                        **arguments,
                                    },
                                },
                            },
                        )
                        result = _result(response)
                        self.assertIs(result.get("isError", False), False)
                        self.assertEqual(
                            json_at(result, "structuredContent", "status"),
                            "unavailable",
                        )

    def test_internal_jwks_ca_preserves_certificate_and_hostname_verification(
        self,
    ) -> None:
        from galadril_mcp_service.server import client_tls_context

        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name(
            [
                x509.NameAttribute(
                    x509.NameOID.COMMON_NAME, "Fixture MCP internal authority"
                )
            ]
        )
        now = datetime.now(UTC)
        certificate = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(days=1))
            .add_extension(
                x509.BasicConstraints(ca=True, path_length=0), critical=True
            )
            .sign(key, hashes.SHA256())
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ca.pem"
            path.write_bytes(
                certificate.public_bytes(serialization.Encoding.PEM)
            )
            with patch.dict(os.environ, {"MCP_TLS_CA_FILE": str(path)}):
                context = client_tls_context()
            self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
            self.assertTrue(context.check_hostname)
            self.assertIn(
                "Fixture MCP internal authority", str(context.get_ca_certs())
            )
            path.write_text("invalid authority")
            with (
                patch.dict(os.environ, {"MCP_TLS_CA_FILE": str(path)}),
                self.assertRaises(ssl.SSLError),
            ):
                client_tls_context()

    async def test_tool_errors_and_oversized_or_malformed_results_are_not_evidence(
        self,
    ) -> None:
        def text(value: str) -> TextContent:
            return TextContent(type="text", text=value)

        settings = MCPAuth(
            issuer="https://auth.example",
            resource="https://mcp.example/law/mcp",
            jwks_url="https://auth.example/jwks",
            scopes=("legal:read",),
        )
        parent, child = "a" * 64, "b" * 64

        def gateway(request: httpx.Request) -> httpx.Response:
            self.assertEqual(
                request.headers["authorization"], "Bearer " + parent
            )
            return httpx.Response(200, json={"token": child, "expires_in": 60})

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(gateway)
        ) as http:
            server = create_server(
                settings,
                http,
                provider="recours_contentieux_administratif.mcp.research@0.4.0",
                verifier=_Verifier(child),
            )
            reply = CallToolResult(content=[text('{"value": "public"}')])

            def register(
                namespace: MCPServer[None], client: httpx.AsyncClient
            ) -> None:
                @namespace.tool()
                def fixture_read() -> CallToolResult:
                    """Return the response for the current transport test case."""
                    return reply

            server.install(
                Provider(register, "Read", (), ("legal:read",)), http
            )

            app = server.namespace_app()
            mcp_client = httpx2.AsyncClient

            def transport(
                *, headers: dict[str, str], timeout: float, trust_env: bool
            ) -> httpx2.AsyncClient:
                return mcp_client(
                    transport=httpx2.ASGITransport(app),
                    headers=headers,
                    timeout=timeout,
                    trust_env=trust_env,
                )

            async def call() -> dict[str, JsonValue]:
                return await delegated_call(
                    http,
                    "https://gateway.example/tools",
                    parent,
                    capability_id="fixture.mcp",
                    resource=settings.resource,
                    endpoint=settings.resource,
                    tool="fixture_read",
                    arguments={},
                )

            async with server.session_manager.run():
                with patch(
                    "galadril_mcp_core.client.httpx2.AsyncClient",
                    side_effect=transport,
                ):
                    self.assertEqual(await call(), {"value": "public"})
                    reply = CallToolResult(
                        content=[text("unstructured fallback")],
                        structured_content={
                            "value": [True, None, {"count": 3}]
                        },
                    )
                    self.assertEqual(
                        await call(), {"value": [True, None, {"count": 3}]}
                    )

                    invalid = {
                        "tool error": CallToolResult(
                            content=[text('{"value": "unconfirmed"}')],
                            structured_content={"value": "unconfirmed"},
                            is_error=True,
                        ),
                        "empty text": CallToolResult(content=[]),
                        "multiple texts": CallToolResult(
                            content=[text("{}"), text("{}")]
                        ),
                        "oversized text": CallToolResult(
                            content=[text("x" * 262145)]
                        ),
                        "non-object JSON": CallToolResult(content=[text("[]")]),
                        "invalid JSON": CallToolResult(
                            content=[text("{invalid json")]
                        ),
                        "oversized structure": CallToolResult(
                            content=[],
                            structured_content={"value": "x" * 262144},
                        ),
                    }
                    for case, invalid_reply in invalid.items():
                        reply = invalid_reply
                        with (
                            self.subTest(case=case),
                            self.assertRaises(MCPUnavailable),
                        ):
                            await call()

    async def test_hub_bootstrap_keeps_namespace_resources_distinct(
        self,
    ) -> None:
        assertions = self

        class FixtureServer:
            def __init__(self, config: Config) -> None:
                if not isinstance(config.app, Starlette):
                    raise AssertionError(
                        "MCP startup did not provide a Starlette app"
                    )
                self.app = config.app

            async def serve(self) -> None:
                async with self.app.router.lifespan_context(self.app):
                    async with httpx.AsyncClient(
                        transport=httpx.ASGITransport(self.app),
                        base_url="https://mcp.example",
                    ) as http:
                        metadata = await http.get(
                            "/.well-known/oauth-protected-resource"
                        )
                        assertions.assertEqual(metadata.status_code, 200)
                        document = _OBJECT.validate_json(
                            metadata.content, strict=True
                        )
                        assertions.assertEqual(
                            document["resource"],
                            "https://mcp.example/",
                        )
                        scopes = set(
                            _TEXTS.validate_python(
                                document["scopes_supported"], strict=True
                            )
                        )
                        assertions.assertLessEqual(
                            {
                                "workspace:use",
                                "legal:read",
                                "documents:read",
                                "documents:write",
                                "data:read",
                            },
                            scopes,
                        )
                        assertions.assertTrue(
                            scopes.isdisjoint(
                                {
                                    "email:read",
                                    "email:write",
                                    "mail:read",
                                    "mail:draft",
                                    "mail:send",
                                }
                            ),
                            scopes,
                        )
                        root = await http.post(
                            "/", json={"method": "tools/list"}
                        )
                        assertions.assertEqual(root.status_code, 401)
                        assertions.assertIn(
                            'resource_metadata="https://mcp.example/.well-known/oauth-protected-resource"',
                            root.headers["www-authenticate"],
                        )
                        for prefix in ("law", "other"):
                            response = await http.get(
                                "/.well-known/oauth-protected-resource/"
                                + prefix
                                + "/mcp"
                            )
                            assertions.assertEqual(response.status_code, 200)
                            namespace_document = _OBJECT.validate_json(
                                response.content, strict=True
                            )
                            assertions.assertEqual(
                                namespace_document["resource"],
                                "https://mcp.example/" + prefix + "/mcp",
                            )
                            assertions.assertEqual(
                                _TEXTS.validate_python(
                                    namespace_document["scopes_supported"],
                                    strict=True,
                                ),
                                ["legal:read"],
                            )
                        assertions.assertEqual(
                            (await http.get("/unknown/mcp")).status_code, 404
                        )

        namespaces = [
            {
                "provider": "recours_contentieux_administratif.mcp.research@0.4.0",
                "capability_id": "fixture." + name,
                "path": "/" + name + "/mcp",
                "scopes": ["legal:read"],
            }
            for name in ("law", "other")
        ]
        namespaces.append(
            {
                "provider": "workspace+recours_contentieux_administratif.mcp.research@0.4.0",
                "capability_id": "fixture.workspace",
                "path": "/",
                "scopes": ["workspace:use"],
            }
        )
        with (
            patch.dict(
                os.environ,
                {
                    "MCP_PUBLIC_ORIGIN": "https://mcp.example",
                    "MCP_NAMESPACES": json.dumps(namespaces),
                    "MCP_OAUTH_ISSUER": "https://auth.example",
                    "MCP_JWKS_URL": "https://auth.example/jwks",
                    "MCP_GATEWAY_TOOLS_URL": "https://gateway.example/tools",
                },
            ),
            patch("galadril_mcp_service.server.uvicorn.Server", FixtureServer),
        ):
            await serve()

    async def test_native_client_sends_only_the_attenuated_grant_to_mcp(
        self,
    ) -> None:
        parent, child = "a" * 64, "b" * 64
        settings = MCPAuth(
            issuer="https://auth.example",
            resource="https://mcp.example/law/mcp",
            jwks_url="https://auth.example/jwks",
            scopes=("legal:read",),
        )
        delegated: list[httpx.Request] = []

        def gateway(request: httpx.Request) -> httpx.Response:
            delegated.append(request)
            self.assertEqual(
                request.headers["authorization"], "Bearer " + parent
            )
            return httpx.Response(200, json={"token": child, "expires_in": 60})

        original_client = httpx.AsyncClient
        async with original_client(
            transport=httpx.MockTransport(gateway)
        ) as http:
            verifier = _Verifier(child)
            server = create_server(
                settings,
                http,
                provider="recours_contentieux_administratif.mcp.research@0.4.0",
                verifier=verifier,
            )

            def register(
                namespace: MCPServer[None], client: httpx.AsyncClient
            ) -> None:
                @namespace.tool()
                def fixture_read() -> dict[str, str]:
                    """Return public fixture data without contacting PISTE."""
                    return {"value": "verified"}

            server.install(
                Provider(register, "Read", (), ("legal:read",)), http
            )

            app = server.namespace_app()

            mcp_client = httpx2.AsyncClient

            def transport(
                *, headers: dict[str, str], timeout: float, trust_env: bool
            ) -> httpx2.AsyncClient:
                self.assertEqual(headers["authorization"], "Bearer " + child)
                return mcp_client(
                    transport=httpx2.ASGITransport(app),
                    headers=headers,
                    timeout=timeout,
                    trust_env=trust_env,
                )

            async with server.session_manager.run():
                with patch(
                    "galadril_mcp_core.client.httpx2.AsyncClient",
                    side_effect=transport,
                ):
                    result = await delegated_call(
                        http,
                        "https://gateway.example/tools",
                        parent,
                        capability_id="fixture.mcp",
                        resource=settings.resource,
                        endpoint=settings.resource,
                        tool="fixture_read",
                        arguments={},
                    )
                    verifier.token = "revoked"
                    with self.assertRaises(MCPUnavailable):
                        await delegated_call(
                            http,
                            "https://gateway.example/tools",
                            parent,
                            capability_id="fixture.mcp",
                            resource=settings.resource,
                            endpoint=settings.resource,
                            tool="fixture_read",
                            arguments={},
                        )
        self.assertEqual(result, {"value": "verified"})
        self.assertEqual(len(delegated), 2)

    async def test_unauthenticated_discovery_is_denied_and_metadata_is_public(
        self,
    ) -> None:
        settings = MCPAuth(
            issuer="https://auth.example",
            resource="https://mcp.example/law/mcp",
            jwks_url="https://auth.example/jwks",
            scopes=("legal:read",),
        )
        async with httpx.AsyncClient() as outgoing:
            server = create_server(
                settings,
                outgoing,
                provider="recours_contentieux_administratif.mcp.research@0.4.0",
                verifier=_Verifier(),
            )
            app = server.namespace_app()
            async with (
                server.session_manager.run(),
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app),
                    base_url="https://mcp.example",
                ) as http,
            ):
                response = await http.post(
                    "/law/mcp",
                    json={"jsonrpc": "2.0", "method": "tools/list", "id": 1},
                )
                self.assertEqual(response.status_code, 401)
                self.assertIn(
                    "resource_metadata", response.headers["www-authenticate"]
                )
                metadata = await http.get(
                    "/.well-known/oauth-protected-resource/law/mcp"
                )
                self.assertEqual(metadata.status_code, 200)
                self.assertEqual(
                    _OBJECT.validate_json(metadata.content, strict=True)[
                        "resource"
                    ],
                    settings.resource,
                )
                listed = await http.post(
                    "/law/mcp",
                    headers={
                        "authorization": "Bearer fixture-token",
                        "accept": "application/json, text/event-stream",
                    },
                    json={"jsonrpc": "2.0", "method": "tools/list", "id": 2},
                )
                self.assertEqual(listed.status_code, 200)
                self.assertEqual(
                    {
                        _TEXT.validate_python(tool["name"], strict=True)
                        for tool in _OBJECTS.validate_python(
                            _result(listed)["tools"], strict=True
                        )
                    },
                    {
                        "search",
                        "fetch",
                        "verify_citation",
                        "search_decisions",
                        "get_decision",
                        "search_norms",
                        "get_norm",
                    },
                )
            names = {tool.name for tool in await server.list_tools()}
            self.assertEqual(
                names,
                {
                    "search",
                    "fetch",
                    "verify_citation",
                    "search_decisions",
                    "get_decision",
                    "search_norms",
                    "get_norm",
                },
            )


if __name__ == "__main__":
    unittest.main()
