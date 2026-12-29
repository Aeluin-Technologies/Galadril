"""Base deployments require neither optional workers nor extension secrets."""

import unittest
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import yaml
from pydantic import JsonValue, TypeAdapter

from plugins.tests.json_assertions import json_at

_DOCUMENT = TypeAdapter(dict[str, JsonValue])
_LIST = TypeAdapter(list[JsonValue])
_INCLUDE_PATH = TypeAdapter(str | list[str])


def _read_manifest(path: Path) -> dict[str, JsonValue]:
    """Load only JSON-compatible data from a deployment manifest."""
    raw = cast(object, yaml.safe_load(path.read_text()))
    return _DOCUMENT.validate_python(raw, strict=True)


class Deployment(unittest.TestCase):
    def test_kubernetes_studio_consent_uses_optional_public_operator_config(
        self,
    ) -> None:
        root = Path(__file__).resolve().parents[2]
        auth = root / "infrastructure/kubernetes/auth.yaml"
        manifests = [
            _DOCUMENT.validate_python(raw, strict=True)
            for raw in cast(
                Iterator[object], yaml.safe_load_all(auth.read_text())
            )
        ]
        deployment = next(
            doc for doc in manifests if doc["kind"] == "Deployment"
        )
        containers = json_at(
            deployment, "spec", "template", "spec", "containers"
        )
        if not isinstance(containers, list):
            self.fail("Auth deployment containers must be a list")
        studio = next(
            container
            for container in containers
            if json_at(container, "name") == "studio"
        )
        self.assertIn(
            {
                "name": "NUXT_PUBLIC_EXTENSION_CONSENT",
                "valueFrom": {
                    "configMapKeyRef": {
                        "name": "galadril-studio-runtime",
                        "key": "NUXT_PUBLIC_EXTENSION_CONSENT",
                        "optional": True,
                    }
                },
            },
            _LIST.validate_python(json_at(studio, "env"), strict=True),
        )

    def test_core_compose_needs_no_plugin(
        self,
    ) -> None:
        root = Path(__file__).resolve().parents[2]
        config = _read_manifest(
            root / "infrastructure/docker/docker-compose.yaml"
        )
        includes = config["include"]
        if not isinstance(includes, list):
            self.fail("Compose includes must be a list")
        for item in includes:
            paths = _INCLUDE_PATH.validate_python(
                json_at(item, "path"), strict=True
            )
            for path in [paths] if isinstance(paths, str) else paths:
                self.assertNotEqual(Path(path).name, "utils-email.yaml")

    def test_base_excludes_optional_worker_and_key_patches(
        self,
    ) -> None:
        root = Path(__file__).resolve().parents[2]
        config = _read_manifest(
            root / "infrastructure/kubernetes/kustomization.yaml"
        )
        self.assertNotIn(
            "utils-email.yaml",
            _LIST.validate_python(json_at(config, "resources"), strict=True),
        )
        self.assertNotIn("patches", config)

    def test_tunnel_is_opt_in_and_mounts_only_its_token(self) -> None:
        root = Path(__file__).resolve().parents[2]
        proxy = _read_manifest(root / "infrastructure/docker/proxy.yaml")
        services = _DOCUMENT.validate_python(
            json_at(proxy, "services"), strict=True
        )
        self.assertNotIn("utils-email-tracker", services)
        tunnel = _DOCUMENT.validate_python(
            json_at(proxy, "services", "tunnel"), strict=True
        )

        self.assertEqual(tunnel["profiles"], ["tunnel"])
        self.assertEqual(
            tunnel["depends_on"],
            {"api-proxy": {"condition": "service_started"}},
        )
        self.assertEqual(tunnel["network_mode"], "service:api-proxy")
        self.assertNotIn("ports", tunnel)
        self.assertIn(
            "@sha256:",
            json_at(proxy, "services", "tunnel", "image", expected=str),
        )

        self.assertEqual(
            tunnel["command"],
            [
                "tunnel",
                "--no-autoupdate",
                "run",
                "--token-file",
                "/run/tunnel/token",
            ],
        )
        self.assertEqual(
            tunnel["volumes"],
            [
                {
                    "type": "bind",
                    "source": "${GALADRIL_TUNNEL_TOKEN_FILE:-../../.local/cloudflared-token}",
                    "target": "/run/tunnel/token",
                    "read_only": True,
                    "bind": {"create_host_path": False},
                }
            ],
        )
        for source in ("environment", "env_file", "secrets", "volumes_from"):
            self.assertNotIn(source, tunnel)


if __name__ == "__main__":
    unittest.main()
