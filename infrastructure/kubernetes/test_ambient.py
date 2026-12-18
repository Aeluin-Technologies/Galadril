"""Exercises shipped Ambient policies on an explicitly isolated test cluster."""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import ssl
import subprocess
import tempfile
import time
import unittest
from collections.abc import Iterable
from pathlib import Path
from typing import cast

import httpx
import yaml

from infrastructure.envoy.testing import identity_files, jwks_bytes, token

ROOT = Path(__file__).absolute().parent
ECHO_IMAGE = "traefik/whoami:v1.12.0@sha256:c4717a8d1f0134a7444e24f881160e033991f23027c6c5a9a3f8fd22e70d1d44"
CURL_IMAGE = "curlimages/curl:8.22.0@sha256:58adaa4e8dca9c988bae2aba4ab3434a0bb2da16bbe3f92dec39ec7785166777"
NODE_IMAGE = "gcr.io/distroless/nodejs26-debian13@sha256:c85d869757a6a10f68079a87b3ec459d5f951369b7836f9733f9dfd732e5f943"


def forwarded_port(output: str) -> int | None:
    """Reads kubectl's allocated port without reserving a racy placeholder."""
    match = re.search(
        r"^Forwarding from 127\.0\.0\.1:([0-9]{1,5}) -> 443$",
        output,
        re.MULTILINE,
    )
    if match is None:
        return None
    port = int(match.group(1))
    return port if 1 <= port <= 65535 else None


def mapping(value: object) -> dict[str, object]:
    """Validate the keys while preserving the original mutable manifest."""
    if not isinstance(value, dict):
        raise TypeError("Expected Kubernetes object")
    if not all(
        isinstance(key, str) for key in cast(dict[object, object], value)
    ):
        raise TypeError("Expected Kubernetes object with string keys")
    return cast(dict[str, object], value)


def objects(value: object) -> list[dict[str, object]]:
    """Read an array of Kubernetes objects before inspecting individual fields."""
    if not isinstance(value, list):
        raise TypeError("Expected Kubernetes object list")
    return [mapping(item) for item in cast(list[object], value)]


def probe_status(output: str) -> int:
    """Require curl's final write-out record before interpreting the status."""
    match = re.search(
        r"(?:^|\n)GALADRIL_HTTP_STATUS=(000|[1-5][0-9]{2})"
        r"(?:\ncommand terminated with exit code [1-9][0-9]*)?\n?\Z",
        output,
    )
    if match is None:
        raise AssertionError("Kubernetes fixture did not report an HTTP status")
    return int(match.group(1))


def kubectl(*args: str, payload: str | None = None, check: bool = True) -> str:
    """Keep checked diagnostics together and unchecked probe stdout machine-readable."""
    result = subprocess.run(
        ["kubectl", *args],
        input=payload,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT if check else subprocess.PIPE,
        timeout=210,
        check=False,
    )
    if check and result.returncode:
        raise RuntimeError(f"kubectl {args} failed: {result.stdout[-10000:]}")
    return result.stdout


def apply_mesh(documents: list[dict[str, object]]) -> None:
    """Start ingress with a programmed waypoint and ready upstream pods."""
    ingress = next(
        item
        for item in documents
        if item["kind"] == "Gateway"
        and mapping(item["metadata"])["name"] == "public-gateway"
    )
    # The isolated cluster exposes TLS exclusively through port-forward.
    metadata = mapping(ingress["metadata"])
    annotations = mapping(metadata.setdefault("annotations", {}))
    annotations["networking.istio.io/service-type"] = "ClusterIP"
    upstreams = [item for item in documents if item is not ingress]
    kubectl("apply", "-f", "-", payload=yaml.safe_dump_all(upstreams))
    deadline = time.monotonic() + 180

    def wait(condition: str, *resources: str) -> None:
        remaining = int(deadline - time.monotonic())
        if remaining <= 0:
            raise TimeoutError(
                f"Mesh readiness deadline expired for {resources}"
            )
        kubectl(
            "wait",
            "--namespace",
            "galadril",
            f"--for=condition={condition}",
            *resources,
            f"--timeout={remaining}s",
        )

    wait("Programmed", "gateways.gateway.networking.k8s.io/api-waypoint")
    wait("Ready", "pods", "--all")
    kubectl("apply", "-f", "-", payload=yaml.safe_dump(ingress))
    wait("Programmed", "gateways.gateway.networking.k8s.io/public-gateway")


class AmbientIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if os.environ.get("GALADRIL_MESH_E2E") != "1":
            raise RuntimeError(
                "Set GALADRIL_MESH_E2E=1 on an isolated test cluster"
            )
        listing = cast(
            object, json.loads(kubectl("get", "namespaces", "-o", "json"))
        )
        items = objects(mapping(listing)["items"])
        if any(
            mapping(item["metadata"])["name"]
            in {"galadril", "galadril-plaintext"}
            for item in items
        ):
            raise RuntimeError(
                "Refusing to replace an existing galadril namespace"
            )
        with tempfile.TemporaryDirectory() as workspace:
            target = Path(workspace)
            for relative in (
                "infrastructure/gol",
                "infrastructure/kubernetes",
                "schemas/avro",
                "schemas/spicedb",
            ):
                source = ROOT.parents[1] / relative
                destination = target / relative
                destination.mkdir(parents=True)
                for file in source.iterdir():
                    if file.is_file() and file.suffix in {
                        ".yaml",
                        ".json",
                        ".avsc",
                        ".zed",
                    }:
                        shutil.copyfile(file, destination / file.name)
            rendered = kubectl(
                "kustomize", str(target / "infrastructure/kubernetes")
            )
        documents: list[dict[str, object]] = []
        for raw in cast(Iterable[object], yaml.safe_load_all(rendered)):
            document = mapping(raw)
            kind = document["kind"]
            if kind in {"Job", "Telemetry"} or (
                kind == "ConfigMap"
                and mapping(document["metadata"])["name"] != "proxy-defaults"
            ):
                continue
            if kind == "Deployment":
                name = str(mapping(document["metadata"])["name"])
                if name not in {"gateway", "registry", "scribe", "auth"}:
                    continue
                port = {
                    "gateway": 8081,
                    "registry": 50053,
                    "scribe": 8091,
                    "auth": 4444,
                }[name]
                pod = mapping(
                    mapping(mapping(document["spec"])["template"])["spec"]
                )
                pod.pop("initContainers", None)
                pod.pop("volumes", None)
                pod["containers"] = [
                    {
                        "name": name,
                        "image": ECHO_IMAGE,
                        "args": [f"--port={port}"],
                        "securityContext": {
                            "runAsNonRoot": True,
                            "allowPrivilegeEscalation": False,
                            "capabilities": {"drop": ["ALL"]},
                            "readOnlyRootFilesystem": True,
                        },
                    }
                ]
                if name == "auth":
                    fixture = objects(pod["containers"])[0]
                    fixture["image"] = NODE_IMAGE
                    fixture["args"] = [
                        "-e",
                        "const http=require('node:http'),fs=require('node:fs'); for(const port of [4444,3000,5225]) http.createServer((q,r)=>{r.setHeader('content-type','application/json');r.end(q.url==='/.well-known/jwks.json'?fs.readFileSync('/keys/jwks.json'):'{}')}).listen(port,'0.0.0.0')",
                    ]
                    fixture["volumeMounts"] = [
                        {"name": "keys", "mountPath": "/keys", "readOnly": True}
                    ]
                    pod["volumes"] = [
                        {
                            "name": "keys",
                            "configMap": {"name": "auth-test-keys"},
                        }
                    ]
            if kind == "Service":
                if mapping(document["metadata"])["name"] == "auth":
                    documents.append(document)
                    continue
                # The echo fixture speaks HTTP; authorization sees the same RPC paths.
                ports = objects(mapping(document["spec"])["ports"])
                for port in ports:
                    port["name"] = "http"
                    port["appProtocol"] = "http"
            documents.append(document)
        documents.append(
            {
                "apiVersion": "v1",
                "kind": "ConfigMap",
                "metadata": {"name": "auth-test-keys", "namespace": "galadril"},
                "data": {"jwks.json": jwks_bytes().decode()},
            }
        )
        namespace = next(
            item for item in documents if item["kind"] == "Namespace"
        )
        kubectl("create", "-f", "-", payload=yaml.safe_dump(namespace))
        cls.addClassCleanup(
            kubectl, "delete", "namespace", "galadril", "--wait=false"
        )
        documents.remove(namespace)
        files = identity_files()
        documents.append(
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "metadata": {
                    "name": "galadril-public-tls",
                    "namespace": "galadril",
                },
                "type": "kubernetes.io/tls",
                "data": {
                    "tls.crt": base64.b64encode(
                        files["identity/gateway/cert.pem"]
                    ).decode(),
                    "tls.key": base64.b64encode(
                        files["identity/gateway/key.pem"]
                    ).decode(),
                },
            }
        )
        for name, namespace_name, account in (
            ("gateway", "galadril", "gateway"),
            ("intake", "galadril", "intake"),
            ("vision", "galadril", "vision"),
            ("scribe", "galadril", "scribe"),
            ("unknown", "galadril", "default"),
            ("plain", "galadril-plaintext", "default"),
        ):
            documents.append(
                {
                    "apiVersion": "v1",
                    "kind": "Pod",
                    "metadata": {
                        "name": f"caller-{name}",
                        "namespace": namespace_name,
                    },
                    "spec": {
                        "serviceAccountName": account,
                        "automountServiceAccountToken": False,
                        "securityContext": {
                            "runAsUser": 1000,
                            "runAsNonRoot": True,
                            "seccompProfile": {"type": "RuntimeDefault"},
                        },
                        "containers": [
                            {
                                "name": "curl",
                                "image": CURL_IMAGE,
                                "command": ["sleep", "3600"],
                                "securityContext": {
                                    "allowPrivilegeEscalation": False,
                                    "capabilities": {"drop": ["ALL"]},
                                },
                            }
                        ],
                    },
                }
            )
        kubectl(
            "create",
            "namespace",
            "galadril-plaintext",
        )
        cls.addClassCleanup(
            kubectl, "delete", "namespace", "galadril-plaintext", "--wait=false"
        )
        apply_mesh(documents)
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        cls.log = open(Path(cls.directory.name) / "port-forward.log", "w+")
        cls.addClassCleanup(cls.log.close)
        cls.forward = subprocess.Popen(
            [
                "kubectl",
                "-n",
                "galadril",
                "port-forward",
                "service/public-gateway-istio",
                ":443",
            ],
            stdout=cls.log,
            stderr=subprocess.STDOUT,
        )
        cls.addClassCleanup(cls.stop_forward)
        for _attempt in range(60):
            cls.log.seek(0)
            port = forwarded_port(cls.log.read())
            if port is not None:
                break
            if cls.forward.poll() is not None:
                cls.log.seek(0)
                raise RuntimeError(
                    f"Ingress port-forward exited: {cls.log.read()}"
                )
            time.sleep(1)
        else:
            raise RuntimeError("Ingress port-forward did not allocate a port")
        cls.endpoint = f"https://127.0.0.1:{port}"
        cls.client = httpx.Client(
            base_url=cls.endpoint,
            verify=ssl.create_default_context(
                cadata=files["identity/gateway/ca.pem"].decode()
            ),
            timeout=10,
            trust_env=False,
        )
        cls.addClassCleanup(cls.client.close)
        status = "no response"
        for _attempt in range(60):
            try:
                response = cls.client.post(
                    "/graphql", headers={"Authorization": "Bearer " + token()}
                )
                status = f"{response.status_code} {response.text}"
                if response.status_code == 200:
                    break
            except httpx.TransportError:
                # Port-forward and ingress listeners may still be starting.
                pass
            if cls.forward.poll() is not None:
                cls.log.seek(0)
                raise RuntimeError(
                    f"Ingress port-forward exited: {cls.log.read()}"
                )
            time.sleep(1)
        else:
            raise RuntimeError(f"Ingress did not become ready: {status}")

    @classmethod
    def stop_forward(cls) -> None:
        cls.forward.terminate()
        try:
            cls.forward.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.forward.kill()
            cls.forward.wait(timeout=5)

    def test_public_tls_rejects_obsolete_versions(self) -> None:
        context = ssl.create_default_context(
            cadata=identity_files()["identity/gateway/ca.pem"].decode()
        )
        context.maximum_version = ssl.TLSVersion.TLSv1_2
        with httpx.Client(verify=context, timeout=5, trust_env=False) as client:
            with self.assertRaises(httpx.TransportError):
                client.post(self.endpoint + "/graphql")

    def test_unenrolled_plaintext_cannot_reach_an_api(self) -> None:
        kubectl(
            "wait",
            "-n",
            "galadril-plaintext",
            "--for=condition=Ready",
            "pod/caller-plain",
            "--timeout=120s",
        )
        status = self.request(
            "plain",
            "registry.galadril.svc.cluster.local:50053",
            "/galadril.registry.v1.Registry/GetRuntimePipeline",
            namespace="galadril-plaintext",
            timeout_seconds=5,
        )
        self.assertEqual(status, 0)

    def test_public_jwt_and_header_integrity(self) -> None:
        for case, signed in (
            ("malformed", "malformed"),
            ("early expiry", token(exp=1)),
            ("expired", token(exp=int(time.time()) - 1)),
            ("missing expiry", token(exp=None)),
            ("other audience", token(aud="other")),
            ("other issuer", token(iss="other")),
        ):
            with self.subTest(case=case):
                self.assertIn(
                    self.client.post(
                        "/graphql",
                        headers={"Authorization": "Bearer " + signed},
                    ).status_code,
                    (401, 403),
                )
        self.assertEqual(self.client.post("/graphql").status_code, 403)
        response = self.client.post(
            "/graphql",
            headers={
                "Authorization": "Bearer " + token(),
                "x-galadril-sub": "forged",
                "x-galadril-role": "admin",
                "x-forwarded-client-cert": "forged",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("X-Galadril-Sub: user-1", response.text)
        self.assertNotIn("forged", response.text)
        self.assertNotIn("X-Galadril-Role: admin", response.text)
        self.assertNotIn("Authorization: Bearer", response.text)
        self.assertIn(
            self.client.post(
                "/internal/chat/tools",
                headers={"Authorization": "Bearer " + token()},
            ).status_code,
            (403, 404),
        )

    def request(
        self,
        caller: str,
        address: str,
        path: str,
        *,
        namespace: str = "galadril",
        timeout_seconds: int = 10,
    ) -> int:
        """Reports the fixture curl status, including 0 for no HTTP response."""
        output = kubectl(
            "-n",
            namespace,
            "exec",
            f"caller-{caller}",
            "--",
            "curl",
            "--silent",
            "--show-error",
            "--max-time",
            str(timeout_seconds),
            "--request",
            "POST",
            "--write-out",
            "\nGALADRIL_HTTP_STATUS=%{http_code}\n",
            f"http://{address}{path}",
            check=False,
        )
        return probe_status(output)

    def test_workload_identity_and_rpc_permissions(self) -> None:
        read = "/galadril.registry.v1.Registry/GetRuntimePipeline"
        write = "/galadril.registry.v1.Registry/PutPipeline"
        discover = "/galadril.registry.v1.Registry/ListTenants"
        for caller in ("gateway", "intake", "vision", "scribe", "unknown"):
            response = self.request(caller, "registry:50053", discover)
            self.assertEqual(
                response, 200 if caller in {"intake", "vision"} else 403
            )
        for caller in ("gateway", "intake", "vision"):
            self.assertEqual(self.request(caller, "registry:50053", read), 200)
        self.assertEqual(self.request("gateway", "registry:50053", write), 200)
        for caller in ("intake", "vision", "scribe", "unknown"):
            self.assertEqual(self.request(caller, "registry:50053", write), 403)
        self.assertEqual(self.request("gateway", "scribe:8091", "/runs"), 200)
        self.assertEqual(self.request("intake", "scribe:8091", "/runs"), 403)
        self.assertEqual(
            self.request("scribe", "gateway:8081", "/internal/chat/tools"), 200
        )
        self.assertEqual(
            self.request("gateway", "gateway:8081", "/graphql"), 403
        )

    def test_direct_pod_addresses_cannot_bypass_waypoint(self) -> None:
        address = kubectl(
            "-n",
            "galadril",
            "get",
            "pods",
            "-l",
            "app.kubernetes.io/name=registry",
            "-o",
            "jsonpath={.items[0].status.podIP}",
        ).strip()
        for caller in ("gateway", "intake", "unknown"):
            response = self.request(
                caller,
                f"{address}:50053",
                "/galadril.registry.v1.Registry/PutPipeline",
            )
            if caller == "gateway":
                self.assertEqual(response, 200)
            else:
                self.assertIn(response, (0, 403))


if __name__ == "__main__":
    unittest.main()
