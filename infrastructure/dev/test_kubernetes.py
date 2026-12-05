"""Production secrets and public certificates belong to cluster operators, not local keys."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path
from typing import cast

import yaml

from infrastructure.dev.galadril_dev.bootstrap import mapping, records

ROOT = Path(__file__).resolve().parents[2]
KUBECTL = Path(sys.argv.pop(1)).resolve()


def _resource_documents(source: str | bytes) -> list[dict[str, object]]:
    return records(cast(object, list(yaml.safe_load_all(source))))


class KubernetesBootstrapTest(unittest.TestCase):
    def test_rendered_application_routes_remain_https_only(self) -> None:
        rendered = subprocess.run(
            [
                str(KUBECTL),
                "kustomize",
                "--load-restrictor",
                "LoadRestrictionsNone",
                str(ROOT / "infrastructure/kubernetes-overlays/production"),
            ],
            capture_output=True,
            check=True,
            timeout=60,
        )
        resources = _resource_documents(rendered.stdout)
        routes = [item for item in resources if item["kind"] == "HTTPRoute"]
        self.assertTrue(routes)
        for route in routes:
            metadata = mapping(route["metadata"])
            spec = mapping(route["spec"])
            for parent in records(spec["parentRefs"]):
                if parent["name"] == "public-gateway":
                    self.assertEqual(
                        parent.get("sectionName"),
                        "https",
                        str(metadata["name"]),
                    )

    def test_public_tls_uses_acme_and_http_gateway_solver(self) -> None:
        resources = _resource_documents(
            (
                ROOT
                / "infrastructure/kubernetes-overlays/production/certificates.yaml"
            ).read_text()
        )
        issuer = next(
            item for item in resources if item["kind"] == "ClusterIssuer"
        )
        issuer_spec = mapping(issuer["spec"])
        acme = mapping(issuer_spec["acme"])
        self.assertEqual(
            acme["server"], "https://acme-v02.api.letsencrypt.org/directory"
        )

        solver = records(acme["solvers"])[0]
        http01 = mapping(solver["http01"])
        gateway_route = mapping(http01["gatewayHTTPRoute"])
        self.assertEqual(
            records(gateway_route["parentRefs"])[0]["name"], "public-gateway"
        )
        certificate = next(
            item for item in resources if item["kind"] == "Certificate"
        )
        certificate_spec = mapping(certificate["spec"])
        self.assertEqual(certificate_spec["secretName"], "galadril-public-tls")
        self.assertEqual(
            mapping(certificate_spec["issuerRef"])["kind"], "ClusterIssuer"
        )
        self.assertFalse(any(item["kind"] == "Secret" for item in resources))

    def test_compiler_credentials_come_from_scoped_vault_role(self) -> None:
        resources = _resource_documents(
            (
                ROOT
                / "infrastructure/kubernetes-overlays/production/compiler-vault.yaml"
            ).read_text()
        )
        auth = next(item for item in resources if item["kind"] == "VaultAuth")
        self.assertEqual(
            mapping(auth["metadata"])["namespace"], "document-compilation"
        )
        auth_spec = mapping(auth["spec"])
        self.assertEqual(
            mapping(auth_spec["kubernetes"])["role"],
            "galadril-document-compiler",
        )
        connection = next(
            item for item in resources if item["kind"] == "VaultConnection"
        )
        self.assertFalse(mapping(connection["spec"])["skipTLSVerify"])
        secret = next(
            item for item in resources if item["kind"] == "VaultStaticSecret"
        )
        secret_spec = mapping(secret["spec"])
        self.assertEqual(
            secret_spec["path"], "galadril/document-compiler-storage"
        )
        self.assertEqual(
            mapping(secret_spec["destination"])["name"],
            "document-compiler-storage",
        )
        self.assertEqual(
            records(secret_spec["rolloutRestartTargets"])[0]["name"],
            "document-compiler",
        )

    def test_bundle_initializer_has_no_credentials_or_api_token(self) -> None:
        resources = _resource_documents(
            (
                ROOT
                / "infrastructure/kubernetes-overlays/document-compiler/sandbox.yaml"
            ).read_text()
        )
        deployment = next(
            item for item in resources if item["kind"] == "Deployment"
        )
        deployment_spec = mapping(deployment["spec"])
        template = mapping(deployment_spec["template"])
        pod = mapping(template["spec"])
        self.assertFalse(pod["automountServiceAccountToken"])
        initializer = next(
            item
            for item in records(pod["initContainers"])
            if item["name"] == "tex-bundle"
        )
        self.assertNotIn("envFrom", initializer)
        self.assertNotIn("env", initializer)
        security = mapping(initializer["securityContext"])
        self.assertEqual(security["capabilities"], {"drop": ["ALL"]})
        self.assertTrue(security["readOnlyRootFilesystem"])
        self.assertEqual(
            [mount["name"] for mount in records(initializer["volumeMounts"])],
            ["bundle", "bundle-bootstrap"],
        )
        self.assertEqual(len(records(pod["containers"])), 1)


if __name__ == "__main__":
    unittest.main()
