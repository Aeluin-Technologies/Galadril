"""Exercises real Envoy TLS, JWT and workload policies against an echo upstream."""

from __future__ import annotations

import io
import json
import ssl
import tarfile
import tempfile
import time
import unittest
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Protocol, TypeGuard, cast
from unittest.mock import Mock, patch

import docker
import httpx
import yaml
from docker.models.containers import Container

from infrastructure.envoy.testing import identity_files, jwks_bytes, token

ROOT = Path(__file__).absolute().parents[1]
ENVOY_IMAGE = "envoyproxy/envoy:v1.39.3@sha256:dd85940439de19a0b6ae8419610363ea0ad351d9a994ea007161c206ec1e1865"
# Block ephemeral source-port allocation before Envoy binds in the shared network namespace.
LISTENER_SYSCTLS = {"net.ipv4.ip_local_reserved_ports": "50052,50054,50056"}
ECHO_IMAGE = "traefik/whoami:v1.12.0@sha256:c4717a8d1f0134a7444e24f881160e033991f23027c6c5a9a3f8fd22e70d1d44"
NODE_IMAGE = "node:26.10.0-trixie@sha256:9965105b7a4e201d7f07268402bb4971670592b46c9b9058cc643961199a1ab6"
CURL_IMAGE = "curlimages/curl:8.22.0@sha256:58adaa4e8dca9c988bae2aba4ab3434a0bb2da16bbe3f92dec39ec7785166777"


class FixtureContainer(Protocol):
    """Docker fixture operations with typed upload and raw port metadata."""

    @property
    def ports(self) -> object: ...

    def put_archive(self, path: str, data: bytes) -> bool: ...


def _is_mapping(value: object) -> TypeGuard[dict[object, object]]:
    return isinstance(value, dict)


def _has_configuration_keys(value: object) -> TypeGuard[dict[str, object]]:
    return _is_mapping(value) and all(isinstance(key, str) for key in value)


def mapping(value: object) -> dict[str, object]:
    """Borrow a validated string-keyed fixture mapping for in-place edits."""
    if not _has_configuration_keys(value):
        raise TypeError("Expected a string-keyed fixture mapping")
    return value


def _is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def records(value: object) -> list[dict[str, object]]:
    """Read an ordered fixture sequence while borrowing its individual mappings."""
    if not _is_list(value):
        raise TypeError("Expected fixture records")
    return [mapping(entry) for entry in value]


def loopback_endpoint(container: FixtureContainer, container_port: int) -> str:
    """Require one daemon-assigned IPv4 loopback endpoint for a fixture listener."""
    bindings = records(mapping(container.ports).get(f"{container_port}/tcp"))
    if len(bindings) != 1:
        raise ValueError(
            f"Expected one binding for container port {container_port}"
        )

    (binding,) = bindings
    host_port = binding.get("HostPort")
    if (
        binding.get("HostIp") != "127.0.0.1"
        or not isinstance(host_port, str)
        or not host_port.isascii()
        or not host_port.isdecimal()
        or not 1 <= int(host_port) <= 65535
    ):
        raise ValueError(
            f"Expected an IPv4 loopback binding for container port {container_port}"
        )
    return f"127.0.0.1:{host_port}"


def upload_fixture(
    container: FixtureContainer, destination: str, files: dict[str, bytes]
) -> None:
    """Stage an in-memory tar archive in a disposable container."""
    if not container.put_archive(destination, archive(files)):
        raise RuntimeError(f"Could not stage fixture files at {destination}")


def archive(files: dict[str, bytes]) -> bytes:
    """Pack read-only fixture files without touching the host filesystem."""
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as bundle:
        for path, content in files.items():
            metadata = tarfile.TarInfo(path)
            metadata.size = len(content)
            metadata.mode = 0o444
            bundle.addfile(metadata, io.BytesIO(content))
    return output.getvalue()


class ProxyIntegrationTest(unittest.TestCase):
    def test_error_pages_escape_diagnostics_and_keep_api_failures_technical(
        self,
    ) -> None:
        diagnostic = '<script>alert("private")</script> & upstream unavailable'
        for profile in ("local", "gateway"):
            with (
                self.proxy(profile, error_body=diagnostic) as ports,
                self.https_client(timeout=5) as client,
            ):
                headers = {
                    "accept": "text/html",
                    "authorization": "Bearer " + token(),
                }
                url = f"https://{ports[8080]}/_proxy-error-fixture"
                response = client.get(url, headers=headers)
                self.assertEqual(response.status_code, 503)
                self.assertIn(
                    "&lt;script&gt;alert(&quot;private&quot;)&lt;/script&gt; &amp; upstream unavailable",
                    response.text,
                )
                self.assertNotIn("<script>", response.text)
                self.assertNotIn("Unavailable</dd>", response.text)
                headers["accept"] = "application/json"
                technical = client.get(url, headers=headers)
                self.assertEqual(technical.status_code, 503)
                self.assertEqual(technical.text, diagnostic)

    def test_browser_local_failures_have_an_independent_error_page(
        self,
    ) -> None:
        with (
            self.proxy("local") as ports,
            self.https_client(timeout=5) as client,
        ):
            url = f"https://{ports[8080]}/login"
            response = client.get(url, headers={"accept": "text/html"})
            self.assertEqual(response.status_code, 503)
            self.assertIn(
                "text/html",
                response.headers["content-type"],
                str(dict(response.headers)) + response.text,
            )
            self.assertIn("Service unavailable", response.text)
            self.assertIn("remote connection failure", response.text)
            self.assertIn("data:image/webp;base64,", response.text)
            self.assertIn("Trace reference", response.text)
            self.assertIn("no-store", response.headers["cache-control"])
            self.assertIn(
                "script-src 'none'", response.headers["content-security-policy"]
            )
            self.assertFalse(
                any(
                    key.startswith("x-galadril-error-")
                    for key in response.headers.keys()
                )
            )
            self.assertEqual(
                int(response.headers["content-length"]), len(response.content)
            )
            request_id = response.headers["x-request-id"]
            self.assertRegex(request_id, r"^[a-f0-9-]{36}$")
            self.assertIn(request_id, response.text)

            for method, accept in (
                ("GET", "application/json"),
                ("POST", "text/html"),
                ("GET", "text/html;q=0, application/json"),
            ):
                technical = client.request(
                    method, url, headers={"accept": accept}
                )
                self.assertEqual(technical.status_code, 503)
                self.assertNotIn("text/html", technical.headers["content-type"])
                self.assertNotIn("<!doctype", technical.text.lower())
            head = client.head(url, headers={"accept": "text/html"})
            self.assertEqual(head.status_code, 503)
            self.assertEqual(head.content, b"")

    def test_cookie_dependent_responses_never_enter_shared_caches(self) -> None:
        for profile in ("local", "gateway"):
            with (
                self.proxy(profile, probe_local=profile == "local") as ports,
                self.https_client(timeout=5) as client,
            ):
                url = f"https://{ports[8080]}/graphql"
                for headers, status in (
                    ({}, 401),
                    ({"authorization": "Bearer " + token()}, 200),
                ):
                    response = client.post(url, headers=headers)
                    self.assertEqual(response.status_code, status)
                    cache_control = {
                        value.strip().lower()
                        for value in response.headers["cache-control"].split(
                            ","
                        )
                    }
                    vary = {
                        name.strip().lower()
                        for name in response.headers["vary"].split(",")
                    }
                    self.assertTrue({"private", "no-store"} <= cache_control)
                    self.assertTrue({"cookie", "authorization"} <= vary)

    @classmethod
    def setUpClass(cls) -> None:
        cls.client = docker.from_env()
        cls.addClassCleanup(cls.client.close)
        cls.directory = tempfile.TemporaryDirectory(prefix="envoy-pki-")
        cls.addClassCleanup(cls.directory.cleanup)
        cls.files = identity_files()
        for path, content in cls.files.items():
            target = Path(cls.directory.name) / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            target.chmod(0o600)

        cls.client.images.pull(ENVOY_IMAGE)
        cls.client.images.pull(ECHO_IMAGE)
        cls.client.images.pull(NODE_IMAGE)
        for profile in (
            "gateway",
            "registry",
            "scribe",
            "egress",
            "local",
            "document-compiler",
        ):
            container = cls.client.containers.create(
                ENVOY_IMAGE,
                command=["--mode", "validate", "-c", "/etc/envoy/config.yaml"],
            )
            try:
                cls.install(container, profile, echo=False)
                container.start()
                status = container.wait(timeout=30)
                if status["StatusCode"] != 0:
                    raise AssertionError(container.logs().decode("utf-8"))
            finally:
                container.remove(force=True)

    @classmethod
    def install(
        cls,
        container: FixtureContainer,
        profile: str,
        *,
        echo: bool,
        upstream_test: bool = False,
        server_identity: str | None = None,
        error_body: str | None = None,
    ) -> None:
        """Stage a real profile, optionally replacing application upstreams with echo."""
        config = (ROOT / f"{profile}.yaml").read_text()
        files = {
            "config.yaml": config.encode(),
            "jwks.json": jwks_bytes(),
            "error-page.lua": (ROOT / "error-page.lua").read_bytes(),
        }
        identity = server_identity or {
            "local": "registry",
            "egress": "intake",
        }.get(profile, profile)
        for filename in ("ca.pem", "cert.pem", "key.pem"):
            files[f"identity/{filename}"] = cls.files[
                f"identity/{identity}/{filename}"
            ]
        for filename in ("cert.pem", "key.pem"):
            files[f"public/{filename}"] = cls.files[
                f"identity/gateway/{filename}"
            ]
        if echo:
            parsed = mapping(cast(object, yaml.safe_load(config)))
            resources = mapping(parsed["static_resources"])
            listeners = records(resources["listeners"])
            clusters = records(resources["clusters"])
            if error_body is not None:
                hosts = cls.public_virtual_hosts(listeners)
                virtual_host = hosts[0]
                virtual_host["routes"] = [
                    {
                        "match": {"path": "/_proxy-error-fixture"},
                        "direct_response": {
                            "status": 503,
                            "body": {"inline_string": error_body},
                        },
                    },
                    *records(virtual_host["routes"]),
                ]
            application = next(
                item for item in clusters if item["name"] == "application"
            )
            application.pop("typed_extension_protocol_options", None)
            application["health_checks"] = [
                {
                    "timeout": "1s",
                    "interval": "1s",
                    "unhealthy_threshold": 1,
                    "healthy_threshold": 1,
                    "http_health_check": {"path": "/healthz"},
                }
            ]
            assignment = mapping(application["load_assignment"])
            endpoints = records(assignment["endpoints"])
            hosts = records(endpoints[0]["lb_endpoints"])
            address = mapping(
                mapping(mapping(next(iter(hosts))["endpoint"])["address"])[
                    "socket_address"
                ]
            )
            address["port_value"] = 8081
            if profile == "local":
                health = next(
                    item for item in listeners if item["name"] == "health"
                )
                mapping(mapping(health["address"])["socket_address"])[
                    "address"
                ] = "0.0.0.0"
                for upstream in clusters:
                    if upstream["name"] not in {
                        "registry",
                        "scribe",
                        "gateway_tools",
                    }:
                        continue
                    upstream.pop("typed_extension_protocol_options", None)
                    upstream["health_checks"] = application["health_checks"]
                    assignment = mapping(upstream["load_assignment"])
                    endpoints = records(assignment["endpoints"])
                    hosts = records(endpoints[0]["lb_endpoints"])
                    mapping(
                        mapping(mapping(hosts[0]["endpoint"])["address"])[
                            "socket_address"
                        ]
                    )["port_value"] = 8081
            if upstream_test:
                if profile == "registry":
                    mapping(
                        mapping(mapping(parsed["admin"])["address"])[
                            "socket_address"
                        ]
                    )["port_value"] = 9903
                    resources["listeners"] = [
                        item for item in listeners if item["name"] != "health"
                    ]
                else:
                    resources["listeners"] = [
                        item
                        for item in listeners
                        if item["name"] != "egress_registry"
                    ]
                    virtual_host = cls.public_virtual_hosts(listeners)[0]
                    routes = records(virtual_host["routes"])
                    graphql = next(
                        item
                        for item in routes
                        if mapping(item["match"]).get("path") == "/graphql"
                    )
                    action = mapping(graphql["route"])
                    action["cluster"] = "registry"
                    action["prefix_rewrite"] = (
                        "/galadril.registry.v1.Registry/GetTenant"
                    )
                    registry = next(
                        item for item in clusters if item["name"] == "registry"
                    )
                    assignment = mapping(registry["load_assignment"])
                    endpoints = records(assignment["endpoints"])
                    hosts = records(endpoints[0]["lb_endpoints"])
                    mapping(
                        mapping(
                            mapping(next(iter(hosts))["endpoint"])["address"]
                        )["socket_address"]
                    )["address"] = "127.0.0.1"
            files["config.yaml"] = yaml.safe_dump(
                parsed, sort_keys=False
            ).encode()
        upload_fixture(container, "/etc/envoy", files)

    @staticmethod
    def public_virtual_hosts(
        listeners: list[dict[str, object]],
    ) -> list[dict[str, object]]:
        """Find the public HTTP routing table without altering its filters."""
        public = next(item for item in listeners if item["name"] == "public")
        chain = records(public["filter_chains"])[0]
        network_filter = records(chain["filters"])[0]
        manager = mapping(network_filter["typed_config"])
        return records(mapping(manager["route_config"])["virtual_hosts"])

    def context(self, identity: str | None = None) -> ssl.SSLContext:
        context = ssl.create_default_context(
            cadata=self.files["identity/gateway/ca.pem"].decode("ascii")
        )
        if identity is not None:
            root = Path(self.directory.name) / "identity" / identity
            context.load_cert_chain(
                str(root / "cert.pem"), str(root / "key.pem")
            )
        return context

    def https_client(
        self, identity: str | None = None, *, timeout: float
    ) -> httpx.Client:
        """Connect to fixture listeners with their CA and no ambient proxy."""
        return httpx.Client(
            verify=self.context(identity), timeout=timeout, trust_env=False
        )

    @contextmanager
    def proxy(
        self,
        profile: str,
        *,
        probe_local: bool = False,
        jwks_identity: str = "hydra",
        error_body: str | None = None,
        transient_studio: bool = False,
    ) -> Generator[dict[int, str]]:
        """Start isolated fixture containers and release each one if setup fails."""
        with ExitStack() as cleanup:
            backend = self.client.containers.run(
                ECHO_IMAGE,
                command=["--port", "8081"],
                detach=True,
                sysctls=LISTENER_SYSCTLS,
                ports={
                    f"{port}/tcp": ("127.0.0.1", 0)
                    for port in (8080, 8443, 50052, 50056, 9902)
                },
            )
            cleanup.callback(backend.remove, force=True)
            keys = None
            if profile == "local":
                keys = self.client.containers.create(
                    NODE_IMAGE,
                    command=[
                        "node",
                        "-e",
                        "const fs=require('fs');require('https').createServer({cert:fs.readFileSync('/etc/cert.pem'),key:fs.readFileSync('/etc/key.pem'),minVersion:'TLSv1.3'},(req,res)=>{res.setHeader('Content-Type','application/json');res.end(fs.readFileSync('/etc/jwks.json'))}).listen(4444,'127.0.0.1')",
                    ],
                    network_mode=f"container:{backend.id}",
                )
                cleanup.callback(keys.remove, force=True)
                upload_fixture(
                    keys,
                    "/etc",
                    {
                        "cert.pem": self.files[
                            f"identity/{jwks_identity}/cert.pem"
                        ],
                        "key.pem": self.files[
                            f"identity/{jwks_identity}/key.pem"
                        ],
                        "jwks.json": jwks_bytes(),
                    },
                )
                keys.start()
            if transient_studio:
                assert keys is not None
                script = "const calls=new Map();require('http').createServer((req,res)=>{if(req.url==='/.well-known/oauth-authorization-server'){res.setHeader('x-fixture-studio','1');res.end('oauth fixture');return;}const key=req.method+req.url;const n=(calls.get(key)||0)+1;calls.set(key,n);res.setHeader('x-fixture-attempt',String(n));res.statusCode=n===1||req.url.endsWith('failed.js')?503:200;res.end('fixture');}).listen(3000,'127.0.0.1')"
                result = keys.exec_run(["node", "-e", script], detach=True)
                if result.exit_code not in (None, 0):
                    raise RuntimeError("Studio fixture startup failed")
            proxy = self.client.containers.create(
                ENVOY_IMAGE,
                command=[
                    "-c",
                    "/etc/envoy/config.yaml",
                    "--log-level",
                    "warn",
                    "--concurrency",
                    "2",
                ],
                network_mode=f"container:{backend.id}",
            )
            cleanup.callback(proxy.remove, force=True)
            self.install(proxy, profile, echo=True, error_body=error_body)
            proxy.start()
            backend.reload()
            ports = {
                port: loopback_endpoint(backend, port)
                for port in (8080, 8443, 50052, 50056, 9902)
            }
            deadline = time.monotonic() + 15
            with httpx.Client(timeout=1, trust_env=False) as client:
                while time.monotonic() < deadline:
                    try:
                        if (
                            client.get(
                                f"http://{ports[9902]}/healthz"
                            ).status_code
                            == 200
                        ):
                            break
                    except httpx.TransportError:
                        # Envoy may not have bound its health listener yet.
                        pass
                    time.sleep(0.1)
                else:
                    self.fail(proxy.logs().decode("utf-8"))
            if probe_local:
                self.client.images.pull(CURL_IMAGE)
                for port, path, method in (
                    (50054, "/galadril.registry.v1.Registry/GetTenant", "POST"),
                    (8092, "/runs", "POST"),
                    (8092, "/models", "GET"),
                    (8082, "/internal/chat/tools", "POST"),
                ):
                    response = self.client.containers.run(
                        CURL_IMAGE,
                        command=[
                            "--silent",
                            "--show-error",
                            "--max-time",
                            "5",
                            "--request",
                            method,
                            "--write-out",
                            "\n%{http_code}",
                            f"http://127.0.0.1:{port}{path}",
                        ],
                        network_mode=f"container:{backend.id}",
                        remove=True,
                    ).decode()
                    self.assertTrue(response.rstrip().endswith("200"), response)
                for bearer, status in (
                    (None, "401"),
                    (token(), "403"),
                    (
                        token(
                            aud="https://mcp.gravitalia.com/workspace/mcp",
                            client_id="fixture-workspace",
                            scope="workspace:use mail:read",
                        ),
                        "200",
                    ),
                ):
                    headers = [
                        "--header",
                        "x-galadril-mcp-client: forged",
                        "--header",
                        "x-galadril-mcp-scopes: forged",
                    ]
                    if bearer is not None:
                        headers.extend(
                            ["--header", "authorization: Bearer " + bearer]
                        )
                    response = self.client.containers.run(
                        CURL_IMAGE,
                        command=[
                            "--silent",
                            "--show-error",
                            "--max-time",
                            "5",
                            "--request",
                            "POST",
                            "--write-out",
                            "\n%{http_code}",
                            *headers,
                            "http://127.0.0.1:8082/internal/mcp/tools",
                        ],
                        network_mode=f"container:{backend.id}",
                        remove=True,
                    ).decode()
                    self.assertTrue(
                        response.rstrip().endswith(status), response
                    )
                    self.assertNotIn("forged", response)
                    if status == "200":
                        self.assertIn(
                            "X-Galadril-Mcp-Client: fixture-workspace", response
                        )
                        self.assertIn(
                            "X-Galadril-Mcp-Scopes: workspace:use mail:read",
                            response,
                        )
                response = self.client.containers.run(
                    CURL_IMAGE,
                    command=[
                        "--silent",
                        "--show-error",
                        "--max-time",
                        "5",
                        "--request",
                        "POST",
                        "--header",
                        "authorization: Bearer " + "a" * 64,
                        "--write-out",
                        "\n%{http_code}",
                        "http://127.0.0.1:8082/internal/mcp/delegated",
                    ],
                    network_mode=f"container:{backend.id}",
                    remove=True,
                ).decode()
                self.assertTrue(response.rstrip().endswith("200"), response)
                self.assertIn("Authorization: Bearer " + "a" * 64, response)
            yield ports

    def test_oauth_discovery_reaches_the_dashboard_without_authentication(
        self,
    ) -> None:
        with self.proxy("local", transient_studio=True) as ports:
            with self.https_client(timeout=10) as client:
                response = client.get(
                    f"https://{ports[8080]}/.well-known/oauth-authorization-server"
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers.get("x-fixture-studio"), "1")

    def test_static_asset_recovery_never_replays_authentication(self) -> None:
        with (
            self.proxy("local", transient_studio=True) as ports,
            self.https_client(timeout=10) as client,
        ):
            origin = f"https://{ports[8080]}"
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                response = client.get(origin + "/_nuxt/ready.js")
                if response.status_code == 200:
                    break
                time.sleep(0.1)
            else:
                self.fail("Studio fixture did not become ready")
            for method in ("GET", "HEAD"):
                response = client.request(method, origin + "/_nuxt/asset.js")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers.get("x-fixture-attempt"), "2")
            response = client.get(origin + "/_nuxt/failed.js")
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.headers.get("x-fixture-attempt"), "2")
            for method, path in (
                ("POST", "/_nuxt/asset.js"),
                ("GET", "/auth/callback"),
                ("POST", "/auth/mfa/verify"),
            ):
                response = client.request(method, origin + path)
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.headers.get("x-fixture-attempt"), "1")

    def test_jwks_rejects_a_trusted_ca_with_the_wrong_server_identity(
        self,
    ) -> None:
        with self.proxy("local", jwks_identity="registry") as ports:
            with self.https_client("gateway", timeout=5) as client:
                response = client.post(
                    f"https://{ports[8080]}/graphql",
                    headers={"Authorization": "Bearer " + token()},
                )
                self.assertEqual(response.status_code, 401)
                self.assertIn("Jwks", response.text)

    def test_single_proxy_routes_local_apis_and_verifies_public_identity(
        self,
    ) -> None:
        with (
            self.proxy("local", probe_local=True) as ports,
            self.https_client(timeout=5) as client,
        ):
            url = f"https://{ports[8080]}/graphql"
            self.assertEqual(
                client.get(
                    f"https://{ports[8080]}/.well-known/jwks.json"
                ).status_code,
                200,
            )
            self.assertEqual(client.post(url).status_code, 401)
            response = client.post(
                url,
                headers={
                    "Authorization": "Bearer " + token(),
                    "x-galadril-sub": "forged",
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn("X-Galadril-Sub: user-1", response.text)
            self.assertNotIn("forged", response.text)
            cookies = {"Cookie": "__Host-galadril-token=" + token()}
            self.assertEqual(client.post(url, headers=cookies).status_code, 403)
            response = client.post(
                url, headers=cookies | {"Origin": f"https://{ports[8080]}"}
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotIn("Cookie:", response.text)
            self.assertEqual(
                client.get(
                    f"https://{ports[8080]}/.well-known/jwks.json"
                ).json(),
                json.loads(jwks_bytes()),
            )
            self.assertEqual(
                client.post(
                    f"https://{ports[8080]}/internal/chat/tools",
                    headers={"Authorization": "Bearer " + token()},
                ).status_code,
                404,
            )

    def test_jwt_rejects_invalid_credentials_and_strips_forged_identity(
        self,
    ) -> None:
        with (
            self.proxy("gateway") as ports,
            self.https_client(timeout=5) as client,
        ):
            url = f"https://{ports[8080]}/graphql"
            self.assertEqual(client.post(url).status_code, 401)
            for invalid, status in (
                ("broken", 401),
                (token(exp=1), 401),
                (token(exp=int(time.time()) - 1), 401),
                (token(iss="https://attacker"), 401),
                (token(aud="other"), 403),
                (token(nbf=int(time.time()) + 3600), 401),
                (token(exp=None), 401),
            ):
                self.assertEqual(
                    client.post(
                        url, headers={"authorization": f"Bearer {invalid}"}
                    ).status_code,
                    status,
                )
            response = client.post(
                url,
                headers={
                    "authorization": "Bearer " + token(),
                    "x-galadril-sub": "attacker",
                    "x-galadril-role": "admin",
                },
            )
            self.assertEqual(response.status_code, 200)
            self.assertIn("X-Galadril-Sub: user-1", response.text)
            self.assertNotIn("attacker", response.text)
            self.assertNotIn("X-Galadril-Role", response.text)
            self.assertNotIn("Authorization: Bearer", response.text)
            self.assertEqual(
                client.post(
                    f"https://{ports[8080]}/internal/chat/tools",
                    headers={"authorization": "Bearer " + token()},
                ).status_code,
                404,
            )
            self.assertEqual(
                client.get(
                    url,
                    headers={
                        "connection": "upgrade",
                        "upgrade": "websocket",
                        "sec-websocket-key": "dGhlIHNhbXBsZSBub25jZQ==",
                        "sec-websocket-version": "13",
                    },
                ).status_code,
                401,
            )

    def test_registry_requires_allowed_certificate_and_readers_cannot_mutate(
        self,
    ) -> None:
        with self.proxy("registry") as ports:
            base = f"https://{ports[50052]}/galadril.registry.v1.Registry/"
            for identity in (None, "unknown", "scribe"):
                with self.https_client(identity, timeout=5) as client:
                    with self.assertRaises(httpx.TransportError):
                        client.post(base + "GetTenant")
            for identity in ("intake", "vision", "gateway"):
                with self.https_client(identity, timeout=5) as client:
                    self.assertEqual(
                        client.post(base + "GetTenant").status_code, 200
                    )
                    self.assertEqual(
                        client.post(base + "ListTenants").status_code,
                        403 if identity == "gateway" else 200,
                    )
                    self.assertEqual(
                        client.post(base + "PutTenant").status_code,
                        200 if identity == "gateway" else 403,
                    )
                    self.assertEqual(
                        client.post(base + "UnexpectedRpc").status_code, 403
                    )
            with httpx.Client(timeout=5, trust_env=False) as client:
                with self.assertRaises(httpx.TransportError):
                    client.post(
                        base.replace("https://", "http://") + "GetTenant"
                    )

    def test_document_compiler_rejects_other_workloads_and_unknown_rpcs(
        self,
    ) -> None:
        with self.proxy("document-compiler") as ports:
            url = f"https://{ports[50056]}/galadril.document_compiler.v1.DocumentCompiler/"
            for identity in (None, "unknown", "scribe", "registry"):
                with self.https_client(identity, timeout=5) as client:
                    with self.assertRaises(httpx.TransportError):
                        client.post(url + "ReadTemplate")
            with self.https_client("gateway", timeout=5) as client:
                for rpc in (
                    "ListTemplates",
                    "ReadTemplate",
                    "PutTemplate",
                    "PublishTemplate",
                    "DeleteTemplate",
                    "Submit",
                    "GetJob",
                    "Cancel",
                    "ReadPdf",
                ):
                    self.assertEqual(client.post(url + rpc).status_code, 200)
                    self.assertEqual(client.get(url + rpc).status_code, 403)
                self.assertEqual(
                    client.post(url + "ExecuteCommand").status_code, 403
                )

    def test_compiler_callback_requires_its_own_workload_identity(self) -> None:
        with self.proxy("gateway") as ports:
            url = f"https://{ports[8443]}/internal/document-compiler/authorize"
            with self.https_client("document-compiler", timeout=5) as client:
                self.assertEqual(client.post(url).status_code, 200)
                self.assertEqual(client.get(url).status_code, 403)
                self.assertEqual(
                    client.post(
                        f"https://{ports[8443]}/internal/chat/tools"
                    ).status_code,
                    403,
                )
            with self.https_client("scribe", timeout=5) as client:
                self.assertEqual(client.post(url).status_code, 403)

    def test_scribe_admits_only_gateway_workload(self) -> None:
        with self.proxy("scribe") as ports:
            url = f"https://{ports[8443]}"
            with self.https_client("gateway", timeout=5) as client:
                self.assertEqual(client.post(url + "/runs").status_code, 200)
                self.assertEqual(
                    client.post(url + "/openai/accounts").status_code, 200
                )
                self.assertEqual(
                    client.get(url + "/openai/accounts").status_code, 403
                )
                for operation in (
                    "parse",
                    "embed",
                    "extract",
                    "recognize",
                    "rank",
                ):
                    self.assertEqual(
                        client.post(
                            url + "/documents/" + operation
                        ).status_code,
                        200,
                    )
                    self.assertEqual(
                        client.get(url + "/documents/" + operation).status_code,
                        403,
                    )
                self.assertEqual(
                    client.post(url + "/documents/unknown").status_code, 403
                )
                self.assertEqual(client.get(url + "/models").status_code, 200)
                for path in ("/capabilities", "/teams", "/plugin-ontologies"):
                    self.assertEqual(client.get(url + path).status_code, 200)
                    self.assertEqual(client.post(url + path).status_code, 403)
                answers = "/generations/" + "a" * 32 + "/answers"
                self.assertEqual(client.post(url + answers).status_code, 200)
                self.assertEqual(client.get(url + answers).status_code, 403)
                self.assertEqual(
                    client.post(
                        url + "/generations/invalid/answers"
                    ).status_code,
                    403,
                )
                self.assertEqual(client.post(url + "/models").status_code, 403)
                self.assertEqual(client.get(url + "/runs").status_code, 403)
                self.assertEqual(
                    client.post(url + "/unexpected").status_code, 403
                )
            with self.https_client("intake", timeout=5) as client:
                with self.assertRaises(httpx.TransportError):
                    client.post(url + "/runs")
                with self.assertRaises(httpx.TransportError):
                    client.get(url + "/models")
                with self.assertRaises(httpx.TransportError):
                    client.post(url + "/openai/accounts")

    def test_proxy_to_proxy_mtls_verifies_the_exact_server_identity(
        self,
    ) -> None:
        for identity, expected in (("registry", 200), ("unknown", 503)):
            with ExitStack() as cleanup:
                backend = self.client.containers.run(
                    ECHO_IMAGE,
                    command=["--port", "8081"],
                    detach=True,
                    sysctls=LISTENER_SYSCTLS,
                    ports={
                        "8080/tcp": ("127.0.0.1", 0),
                        "50052/tcp": ("127.0.0.1", 0),
                        "9902/tcp": ("127.0.0.1", 0),
                    },
                )
                cleanup.callback(backend.remove, force=True)
                containers: list[Container] = []
                for profile in ("registry", "gateway"):
                    proxy = self.client.containers.create(
                        ENVOY_IMAGE,
                        command=[
                            "-c",
                            "/etc/envoy/config.yaml",
                            "--log-level",
                            "warn",
                            "--concurrency",
                            "2",
                            "--disable-hot-restart",
                        ],
                        network_mode=f"container:{backend.id}",
                    )
                    cleanup.callback(proxy.remove, force=True)
                    containers.append(proxy)
                    self.install(
                        proxy,
                        profile,
                        echo=True,
                        upstream_test=True,
                        server_identity=identity
                        if profile == "registry"
                        else None,
                    )
                    proxy.start()
                backend.reload()
                public_endpoint = loopback_endpoint(backend, 8080)
                registry_endpoint = loopback_endpoint(backend, 50052)
                with self.https_client("gateway", timeout=2) as client:
                    deadline = time.monotonic() + 15
                    while time.monotonic() < deadline:
                        try:
                            response = client.post(
                                f"https://{registry_endpoint}"
                                "/galadril.registry.v1.Registry/GetTenant"
                            )
                            if response.status_code == 200:
                                break
                        except httpx.TransportError:
                            # Registry's TLS listener may still be starting.
                            pass
                        time.sleep(0.1)
                    else:
                        self.fail("Registry proxy did not become ready")
                with self.https_client(timeout=2) as client:
                    deadline = time.monotonic() + 15
                    while time.monotonic() < deadline:
                        try:
                            response = client.post(
                                f"https://{public_endpoint}/graphql",
                                headers={"authorization": "Bearer " + token()},
                            )
                            if response.status_code == expected:
                                break
                        except httpx.TransportError:
                            # Wait for listeners and upstream clusters to converge.
                            pass
                        time.sleep(0.1)
                    else:
                        self.fail(
                            f"Proxy-to-proxy TLS for {identity} expected {expected}; "
                            f"proxy logs: {[proxy.logs(tail=20).decode('utf-8') for proxy in containers]}"
                        )
                    self.assertEqual(response.status_code, expected)
                    if identity == "unknown":
                        self.assertIn(
                            "remote connection failure", response.text
                        )


@dataclass(slots=True)
class _FixtureContainer:
    ports: object = None
    uploads: dict[str, bytes] = field(default_factory=dict)

    def put_archive(self, path: str, data: bytes) -> bool:
        self.uploads[path] = data
        return True


class ProxyFixtureTest(unittest.TestCase):
    def test_published_port_must_have_one_ipv4_loopback_binding(self) -> None:
        binding = {"HostIp": "127.0.0.1", "HostPort": "49152"}
        self.assertEqual(
            loopback_endpoint(_FixtureContainer({"8080/tcp": [binding]}), 8080),
            "127.0.0.1:49152",
        )
        for invalid in (
            [],
            [binding, binding],
            [{**binding, "HostIp": "0.0.0.0"}],
            [{**binding, "HostPort": "0"}],
            [{**binding, "HostPort": "65536"}],
        ):
            with self.subTest(binding=invalid), self.assertRaises(ValueError):
                loopback_endpoint(
                    _FixtureContainer({"8080/tcp": invalid}), 8080
                )

    def test_proxy_reserves_grpc_listeners_before_opening_connections(
        self,
    ) -> None:
        options: dict[str, object] = {}

        def run(_image: str, **settings: object) -> None:
            options.update(settings)
            raise RuntimeError("stop before network creation")

        client = SimpleNamespace(containers=SimpleNamespace(run=run))
        fixture = ProxyIntegrationTest()
        with (
            patch.object(fixture, "client", new=client, create=True),
            self.assertRaisesRegex(
                RuntimeError, "stop before network creation"
            ),
            fixture.proxy("local"),
        ):
            self.fail("An incomplete proxy fixture must not be yielded")

        self.assertEqual(
            options.get("sysctls"),
            {"net.ipv4.ip_local_reserved_ports": "50052,50054,50056"},
        )

    def test_echo_container_is_removed_if_proxy_creation_fails(self) -> None:
        release_echo = Mock()
        echo = SimpleNamespace(id="fixture-echo", remove=release_echo)
        client = SimpleNamespace(
            containers=SimpleNamespace(
                run=Mock(return_value=echo),
                create=Mock(
                    side_effect=RuntimeError("fixture proxy creation failed")
                ),
            )
        )
        fixture = ProxyIntegrationTest()
        with (
            patch.object(fixture, "client", new=client, create=True),
            self.assertRaisesRegex(
                RuntimeError, "fixture proxy creation failed"
            ),
            fixture.proxy("gateway"),
        ):
            self.fail("An incomplete proxy fixture must not be yielded")

        release_echo.assert_called_once_with(force=True)

    def test_echo_container_is_removed_if_proxy_cleanup_fails(self) -> None:
        release_echo = Mock()
        echo = SimpleNamespace(id="fixture-echo", remove=release_echo)
        proxy = SimpleNamespace(
            remove=Mock(
                side_effect=RuntimeError("fixture proxy cleanup failed")
            ),
        )
        client = SimpleNamespace(
            containers=SimpleNamespace(
                run=Mock(return_value=echo),
                create=Mock(return_value=proxy),
            )
        )
        fixture = ProxyIntegrationTest()
        with (
            patch.object(fixture, "client", new=client, create=True),
            patch.object(
                fixture,
                "install",
                side_effect=RuntimeError("fixture staging failed"),
            ),
            self.assertRaisesRegex(
                RuntimeError, "fixture proxy cleanup failed"
            ),
            fixture.proxy("gateway"),
        ):
            self.fail("An incomplete proxy fixture must not be yielded")

        release_echo.assert_called_once_with(force=True)

    def test_https_client_uses_fixture_tls_without_ambient_proxy(self) -> None:
        fixture = ProxyIntegrationTest()
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with (
            patch.object(fixture, "context", return_value=tls) as context,
            patch.object(httpx, "Client") as http_client,
        ):
            fixture.https_client("gateway", timeout=5)

        context.assert_called_once_with("gateway")
        http_client.assert_called_once_with(
            verify=tls, timeout=5, trust_env=False
        )

    def test_error_route_keeps_other_routes_and_public_transport(self) -> None:
        container = _FixtureContainer()
        with patch.object(
            ProxyIntegrationTest, "files", new=identity_files(), create=True
        ):
            ProxyIntegrationTest.install(
                container, "gateway", echo=True, error_body="fixture"
            )

        with tarfile.open(
            fileobj=io.BytesIO(container.uploads["/etc/envoy"])
        ) as bundle:
            config = bundle.extractfile("config.yaml")
            assert config is not None
            with config:
                staged = mapping(cast(object, yaml.safe_load(config)))

        original = mapping(
            cast(object, yaml.safe_load((ROOT / "gateway.yaml").read_text()))
        )
        original_listeners = records(
            mapping(original["static_resources"])["listeners"]
        )
        staged_listeners = records(
            mapping(staged["static_resources"])["listeners"]
        )
        original_public = next(
            row for row in original_listeners if row["name"] == "public"
        )
        staged_public = next(
            row for row in staged_listeners if row["name"] == "public"
        )
        original_chain = records(original_public["filter_chains"])[0]
        staged_chain = records(staged_public["filter_chains"])[0]
        self.assertEqual(
            staged_chain["transport_socket"], original_chain["transport_socket"]
        )

        original_routes = ProxyIntegrationTest.public_virtual_hosts(
            original_listeners
        )[0]["routes"]
        staged_routes = records(
            ProxyIntegrationTest.public_virtual_hosts(staged_listeners)[0][
                "routes"
            ]
        )
        self.assertEqual(
            staged_routes[0]["match"], {"path": "/_proxy-error-fixture"}
        )
        self.assertEqual(staged_routes[1:], original_routes)


if __name__ == "__main__":
    unittest.main()
