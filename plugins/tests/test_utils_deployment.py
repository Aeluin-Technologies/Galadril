"""Email deployment needs private durable state rather than a stateless worker."""

import secrets
import stat
import tempfile
import unittest
from pathlib import Path
from typing import cast

import yaml
from galadril_plugins.utils.provision import initialize, initialize_tracking
from pydantic import JsonValue, TypeAdapter

from plugins.tests.json_assertions import json_at

_DOCUMENT = TypeAdapter(dict[str, JsonValue])


def _read_manifest(path: Path) -> dict[str, JsonValue]:
    """Load only JSON-compatible data from a deployment manifest."""
    raw = cast(object, yaml.safe_load(path.read_text()))
    return _DOCUMENT.validate_python(raw, strict=True)


class Deployment(unittest.TestCase):
    def test_initialization_creates_private_keys_without_overwriting(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "private"
            initialize(root)
            self.assertEqual(stat.S_IMODE(root.stat().st_mode), 0o700)
            capture = (root / "tracking-key").read_text()
            self.assertGreaterEqual(len(capture.strip()), 32)
            self.assertEqual(
                stat.S_IMODE((root / "tracking-key").stat().st_mode), 0o600
            )
            key = (root / "service-key").read_text()
            self.assertFalse(secrets.compare_digest(capture, key))
            self.assertGreaterEqual(len(key.strip()), 32)
            self.assertEqual(
                stat.S_IMODE((root / "service-key").stat().st_mode), 0o600
            )
            keyring_path = root / "keyring.json"
            self.assertEqual(stat.S_IMODE(keyring_path.stat().st_mode), 0o600)
            keyring = _DOCUMENT.validate_json(keyring_path.read_bytes())
            active_version = json_at(keyring, "active", expected=str)
            self.assertTrue(
                json_at(keyring, "keys", active_version, expected=str)
            )
            with self.assertRaises(FileExistsError):
                initialize(root)
            self.assertTrue(
                secrets.compare_digest((root / "service-key").read_text(), key)
            )

    def test_tracking_key_upgrade_preserves_existing_connection_secrets(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "service-key").write_text("existing-key")
            initialize_tracking(root)
            capture = (root / "tracking-key").read_text()
            with self.assertRaises(FileExistsError):
                initialize_tracking(root)
            self.assertTrue(
                secrets.compare_digest(
                    (root / "tracking-key").read_text(), capture
                )
            )
            self.assertEqual((root / "service-key").read_text(), "existing-key")

    def test_standard_compose_starts_utils_without_an_optional_overlay(
        self,
    ) -> None:
        root = Path(__file__).resolve().parents[2]
        config = _read_manifest(
            root / "infrastructure/docker/docker-compose.yaml"
        )
        includes = config["include"]
        if not isinstance(includes, list):
            self.fail("Compose includes must be a list")
        self.assertIn(
            "utils-email.yaml",
            [json_at(item, "path", expected=str) for item in includes],
        )

    def test_standard_kubernetes_includes_the_email_worker_and_key_patches(
        self,
    ) -> None:
        root = Path(__file__).resolve().parents[2]
        config = _read_manifest(
            root / "infrastructure/kubernetes/kustomization.yaml"
        )
        resources = config["resources"]
        patches = config["patches"]
        if not isinstance(resources, list) or not isinstance(patches, list):
            self.fail("Kustomize resources and patches must be lists")
        self.assertIn("utils-email.yaml", resources)
        self.assertIn({"path": "utils-gateway.yaml"}, patches)
        self.assertIn({"path": "utils-scribe.yaml"}, patches)

    def test_compose_worker_has_persistence_and_no_public_port(self) -> None:
        root = Path(__file__).resolve().parents[2]
        config = _read_manifest(root / "infrastructure/docker/utils-email.yaml")
        services = _DOCUMENT.validate_python(
            json_at(config, "services"), strict=True
        )
        self.assertEqual(set(services), {"utils-email"})

        worker = json_at(config, "services", "utils-email")
        if not isinstance(worker, dict):
            self.fail("The email service must have a Compose mapping")
        self.assertEqual(worker["command"], ["utils", "email"])
        self.assertIs(worker["read_only"], True)
        self.assertEqual(worker["tmpfs"], ["/tmp:size=32m,mode=1777"])
        self.assertNotIn("ports", worker)
        self.assertNotIn("profiles", worker)
        self.assertEqual(worker["network_mode"], "service:api-proxy")
        environment = _DOCUMENT.validate_python(
            json_at(worker, "environment"), strict=True
        )
        self.assertNotIn("UTILS_TRACKING_KEY_FILE", environment)
        self.assertNotIn("UTILS_TRACKING_PUBLIC_URL", environment)

        volumes = worker["volumes"]
        if not isinstance(volumes, list):
            self.fail("Email service volumes must be a list")
        self.assertCountEqual(
            [json_at(mount, "target", expected=str) for mount in volumes],
            ["/var/lib/galadril/utils", "/run/galadril-utils"],
        )
        state = next(
            item
            for item in volumes
            if isinstance(item, dict)
            and item.get("target") == "/var/lib/galadril/utils"
        )
        self.assertIs(json_at(state, "bind", "create_host_path"), False)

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
                    "source": "${GALADRIL_UTILS_TUNNEL_TOKEN_FILE:-../../.local/utils-email/cloudflare/token}",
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
