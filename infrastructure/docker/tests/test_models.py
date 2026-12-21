"""Checks native Compose merging for shipped and E2E deployment parity."""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import tempfile
import unittest
from collections.abc import Mapping
from pathlib import Path
from unittest.mock import patch

from infrastructure.dev.galadril_dev.bootstrap import Bootstrap
from infrastructure.docker.tests.configuration import (
    compose_services,
    load_json,
    mapping,
    records,
    strings,
    text,
)

ROOT = Path(__file__).absolute().parents[3]


_FIXTURE_ENVIRONMENT = {
    "E2E_CONFIG_VOLUME": "galadril-model-test",
    "E2E_SCRIBE_ENABLED": "",
    "SCRIBE_ENABLED": "false",
    "SEARXNG_SECRET": "model-search-only-01234567890123456789",
    "GALADRIL_AUTH_PASSWORD": "model-test-only",
    "HYDRA_DATABASE_PASSWORD": "model-test-only",
    "POLIS_DATABASE_PASSWORD": "model-test-only",
    "HYDRA_SYSTEM_SECRET": "model-test-only-01234567890123456789",
    "POLIS_ENCRYPTION_KEY": "model-test-only-012345678901234567",
    "POLIS_API_KEY": "model-test-only",
    "POLIS_CLIENT_SECRET_VERIFIER": "model-test-only",
    "AUTH_CLIENT_SECRET": "model-test-only",
    "AUTH_SESSION_SECRET": "model-test-only-01234567890123456789",
    "AUTH_GATEWAY_KEY": "model-private-gateway-key-01234567890123456789",
    "SSO_PROVISIONING_KEY": "model-provisioning-only-01234567890123456789",
}


def _render_services(
    path: str,
    *,
    profiles: tuple[str, ...],
    environment: Mapping[str, str],
    env_file: Path | None = None,
    overlays: tuple[str, ...] = (),
) -> dict[str, dict[str, object]]:
    result = subprocess.run(
        [
            str(ROOT / "infrastructure/docker/docker-compose"),
            "--env-file",
            str(env_file) if env_file is not None else os.devnull,
            *(
                argument
                for profile in profiles
                for argument in ("--profile", profile)
            ),
            "--file",
            str(ROOT / path),
            *(
                argument
                for overlay in overlays
                for argument in ("--file", str(ROOT / overlay))
            ),
            "config",
            "--format",
            "json",
        ],
        env={"PATH": os.environ.get("PATH", os.defpath), **environment},
        capture_output=True,
        check=False,
        text=True,
        timeout=30,
    )
    if result.returncode:
        # Diagnostics can contain expanded credential values from the fixture.
        raise RuntimeError(
            f"Compose config for {path} failed with status {result.returncode}"
        )
    return compose_services(result.stdout)


def model(
    path: str,
    *,
    profiles: tuple[str, ...] = (),
    environment: Mapping[str, str] | None = None,
) -> dict[str, dict[str, object]]:
    """Render Compose from checked-in manifests and explicit synthetic settings."""
    values = _FIXTURE_ENVIRONMENT | dict(environment or {})
    return _render_services(path, profiles=profiles, environment=values)


class ComposeRenderingTest(unittest.TestCase):
    def test_bronze_has_one_hardened_runtime_and_one_group(self) -> None:
        path = "infrastructure/docker/docker-compose.yaml"
        repository = "ghcr.io/aeluin-technologies/galadril-intake"
        for variant in ("jvm", "native"):
            image = f"{repository}-{variant}:latest"
            environment: dict[str, str] = (
                {"GALADRIL_INTAKE_IMAGE": image} if variant == "native" else {}
            )
            services = model(path, environment=environment)
            self.assertEqual(
                [name for name in services if name.startswith("intake")],
                ["intake"],
            )
            worker = services["intake"]
            self.assertEqual(worker["image"], image)
            self.assertNotIn("platform", worker)
            self.assertTrue(worker["read_only"])
            self.assertEqual(worker["user"], "65532:65532")
            self.assertEqual(worker["cap_drop"], ["ALL"])
            self.assertIn(
                "/run/intake-runtime:rw,nosuid,nodev,exec,size=4m,"
                "mode=0700,uid=65532,gid=65532",
                strings(worker["tmpfs"]),
            )
            self.assertIsNone(worker.get("command"))
            env = mapping(worker["environment"])
            self.assertNotIn("KAFKA_CONSUMER_GROUP", env)
            self.assertNotIn("AWS_SECRET_ACCESS_KEY", env)
            self.assertEqual(env["INTAKE_BOOTSTRAP_PATH"], "/connectors.yaml")
            relay = mapping(services["s3-notifications"]["depends_on"])
            self.assertEqual(
                mapping(relay["notification-topic"])["condition"],
                "service_completed_successfully",
            )
            command = strings(services["notification-topic"]["command"])
            self.assertIn("s3-notification", command)
            self.assertIn("--if-not-exists", command)

    def test_model_does_not_inherit_ambient_credentials_or_discover_dotenv(
        self,
    ) -> None:
        calls: list[tuple[list[str], Mapping[str, str]]] = []

        def render(
            args: list[str], *, env: Mapping[str, str], **_options: object
        ) -> subprocess.CompletedProcess[str]:
            calls.append((args, env))
            return subprocess.CompletedProcess(
                args, 0, stdout='{"services":{"gateway":{}}}'
            )

        with (
            patch.dict(
                os.environ,
                {"GALADRIL_FIXTURE_FOREIGN_SECRET": "fixture-value"},
                clear=True,
            ),
            patch.object(subprocess, "run", new=render),
        ):
            self.assertEqual(
                model("infrastructure/docker/docker-compose.yaml"),
                {"gateway": {}},
            )

        ((arguments, environment),) = calls
        self.assertFalse("GALADRIL_FIXTURE_FOREIGN_SECRET" in environment)
        self.assertEqual(arguments[1:3], ["--env-file", os.devnull])

    def test_render_failure_reports_status_without_echoing_command_streams(
        self,
    ) -> None:
        result = subprocess.CompletedProcess(
            [],
            17,
            stdout="fixture-sensitive-output",
            stderr="fixture-sensitive-diagnostic",
        )
        with (
            patch.object(subprocess, "run", return_value=result),
            self.assertRaisesRegex(
                RuntimeError, "failed with status 17"
            ) as failure,
        ):
            model("infrastructure/docker/docker-compose.yaml")

        self.assertNotIn("fixture-sensitive", str(failure.exception))


class ComposeModelTest(unittest.TestCase):
    def test_existing_worker_owns_the_private_model_listener(self) -> None:
        path = "infrastructure/docker/docker-compose.yaml"
        settings = _FIXTURE_ENVIRONMENT | {
            "GALADRIL_MODEL_SNAPSHOT_DIR": "/operator/snapshots",
            "GALADRIL_RAY_WORKER_IMAGE": "ray-cpu-fixture",
            "SCRIBE_OPENAI_API_KEY": "synthetic-legacy-key",
            "SCRIBE_DOCUMENT_EXTRACTION_MODEL": "legacy",
            "GALADRIL_MODEL_PLATFORM_OWNER": "tenant:owner",
            "VISION_RAY_JOURNAL_DATABASE_URL": "test-only-journal",
        }
        services = _render_services(
            path,
            profiles=("vision-local-worker",),
            environment=settings,
            overlays=("infrastructure/docker/models.yaml",),
        )
        self.assertEqual(services["vision-worker"]["image"], "ray-cpu-fixture")
        self.assertNotIn("ports", services["vision-worker"])
        scribe = mapping(services["scribe"]["environment"])
        self.assertEqual(scribe["SCRIBE_OPENAI_API_KEY"], "")
        self.assertEqual(scribe["SCRIBE_DOCUMENT_EXTRACTION_MODEL"], "")
        self.assertEqual(
            mapping(services["scribe"]["environment"])["SCRIBE_DEFAULT_MODEL"],
            "registry",
        )
        self.assertEqual(
            mapping(services["gateway"]["environment"])[
                "GALADRIL_MODEL_RAY_URL"
            ],
            "http://127.0.0.1:8409",
        )
        self.assertIn(
            "registry-gateway-key", str(services["registry"]["volumes"])
        )
        self.assertNotIn(
            "model-scribe-key", str(services["vision-worker"]["volumes"])
        )
        self.assertNotIn("model-vision-key", str(services["scribe"]["volumes"]))

    def test_studio_accepts_oauth_pins_at_startup_without_changing_image(
        self,
    ) -> None:
        path = "infrastructure/docker/docker-compose.yaml"
        pin = (
            '[{"capabilityId":"fixture.input.source","version":"1.0.0",'
            '"provider":"google","clientId":"reviewed-operator-client",'
            '"scope":"profile","route":"/settings/fixture"}]'
        )
        base = model(path)["studio"]
        configured = model(
            path, environment={"NUXT_PUBLIC_EXTENSION_CONSENT": pin}
        )["studio"]
        self.assertEqual(configured["image"], base["image"])
        self.assertEqual(
            mapping(base["environment"])["NUXT_PUBLIC_EXTENSION_CONSENT"],
            "",
        )
        self.assertEqual(
            mapping(configured["environment"])["NUXT_PUBLIC_EXTENSION_CONSENT"],
            pin,
        )

    def test_utils_ui_reuses_studio_and_mounts_only_operator_configuration(
        self,
    ) -> None:
        path = "infrastructure/docker/docker-compose.yaml"
        environment = _FIXTURE_ENVIRONMENT | {
            "GALADRIL_STUDIO_IMAGE": "studio-fixture@sha256:" + "a" * 64,
            "GALADRIL_EXECUTABLE_CAPABILITY_CATALOG": "/operator/catalog.json",
            "GALADRIL_EXTENSION_SERVICES_FILE": "/operator/bridges.json",
        }
        base = _render_services(path, profiles=(), environment=environment)
        installed = _render_services(
            path,
            profiles=(),
            environment=environment,
            overlays=("infrastructure/docker/utils-email.yaml",),
        )
        self.assertEqual(installed["studio"]["image"], base["studio"]["image"])
        self.assertNotIn("utils-email", base)
        self.assertIn("utils-email", installed)
        self.assertNotIn(
            "EXTENSION_TRUSTED_UI_DIR",
            mapping(installed["gateway"]["environment"]),
        )
        for owner, variable, source, target in (
            (
                "gateway",
                "EXTENSION_SERVICES_FILE",
                "/operator/bridges.json",
                "/etc/galadril/extension-services.json",
            ),
            (
                "registry",
                "REGISTRY_EXECUTABLE_CAPABILITY_CATALOG_PATH",
                "/operator/catalog.json",
                "/etc/galadril/executable-capabilities.json",
            ),
        ):
            with self.subTest(service=owner):
                self.assertNotIn(variable, mapping(base[owner]["environment"]))
                self.assertEqual(
                    mapping(installed[owner]["environment"])[variable], target
                )
                mounts = [
                    (service, volume)
                    for service, config in installed.items()
                    for volume in records(config.get("volumes", []))
                    if volume.get("source") == source
                ]
                self.assertEqual(len(mounts), 1)
                for service, mount in mounts:
                    self.assertEqual(service, owner)
                    self.assertEqual(mount["target"], target)
                    self.assertIs(mount["read_only"], True)
                    self.assertFalse(
                        mapping(mount.get("bind", {})).get("create_host_path")
                    )

    def test_local_search_has_no_public_listener_or_paid_provider_fallback(
        self,
    ) -> None:
        services = model("infrastructure/docker/docker-compose.yaml")
        self.assertNotIn("ports", services["searxng"])
        self.assertIn("@sha256:", str(services["searxng"]["image"]))
        gateway = mapping(services["gateway"]["environment"])
        scribe = mapping(services["scribe"]["environment"])
        self.assertEqual(gateway["PENGOLO_WEB_SEARCH_PROVIDER"], "searxng")
        self.assertIn("searxng", mapping(services["gateway"]["depends_on"]))
        self.assertEqual(scribe["SCRIBE_WEB_SEARCH_PROVIDER"], "gateway")
        self.assertEqual(gateway["PENGOLO_CHATGPT_ENABLED"], "false")
        self.assertEqual(scribe["SCRIBE_CHATGPT_ENABLED"], "false")
        ports = records(services["api-proxy"]["ports"])
        self.assertTrue(
            any(
                str(port["target"]) == "1455"
                and port.get("host_ip") == "127.0.0.1"
                for port in ports
            )
        )

    def test_development_environment_is_private_complete_and_repeatable(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for relative in (
                "infrastructure/docker/.env.example",
                "infrastructure/docker/connectors.yaml",
                "infrastructure/envoy/local.yaml",
            ):
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / relative, target)
            bootstrap = Bootstrap(root)
            asyncio.run(bootstrap.initialize())
            environment = root / ".local/dev/compose.env"
            tracking = root / ".local/dev/utils-email/private/tracking-key"
            catalog = (
                root / ".local/dev/utils-email/executable-capabilities.json"
            )
            self.assertFalse(tracking.exists())
            self.assertFalse(catalog.exists())
            bootstrap.update_environment({"GALADRIL_DEV_UTILS": "1"})
            asyncio.run(bootstrap.initialize())
            self.assertEqual(load_json(catalog), {"capabilities": []})
            self.assertEqual(
                load_json(catalog.parent / "extension-services.json"),
                {"version": 1, "services": []},
            )
            operator_catalog = (
                b'{"capabilities":[], "legacy_capabilities":[]}\n'
            )
            catalog.write_bytes(operator_catalog)
            initial, tracking_key = (
                environment.read_bytes(),
                tracking.read_bytes(),
            )
            asyncio.run(bootstrap.initialize())
            self.assertEqual(environment.read_bytes(), initial)
            self.assertEqual(tracking.read_bytes(), tracking_key)
            self.assertEqual(catalog.read_bytes(), operator_catalog)
            self.assertEqual(environment.stat().st_mode & 0o777, 0o600)
            self.assertEqual(tracking.stat().st_mode & 0o777, 0o600)
            deployment = _render_services(
                "infrastructure/docker/docker-compose.yaml",
                profiles=("local-auth",),
                environment={},
                env_file=environment,
            )
            self.assertEqual(
                mapping(deployment["studio"]["environment"])[
                    "AUTH_LOCAL_LOGIN_ENABLED"
                ],
                "true",
            )
            self.assertIn("kratos", deployment)
            values = mapping(deployment["postgres"]["environment"])
            passwords = [
                text(values[name])
                for name in (
                    "POLIS_DATABASE_PASSWORD",
                    "HYDRA_DATABASE_PASSWORD",
                    "KRATOS_DATABASE_PASSWORD",
                    "GALADRIL_AUTH_PASSWORD",
                )
            ]
            for password in passwords:
                self.assertTrue(
                    len(password) == 64
                    and all(digit in "0123456789abcdef" for digit in password),
                    "Expected a generated hexadecimal password",
                )
            self.assertEqual(len(set(passwords)), len(passwords))

    def test_only_gateway_receives_authentication_database_credentials(
        self,
    ) -> None:
        services = model("infrastructure/docker/docker-compose.yaml")
        studio = mapping(services["studio"]["environment"])
        gateway = mapping(services["gateway"]["environment"])
        self.assertNotIn("AUTH_DATABASE_URL", studio)
        self.assertIn("AUTH_DATABASE_URL", gateway)
        self.assertEqual(
            studio["AUTH_GATEWAY_KEY"], gateway["AUTH_GATEWAY_KEY"]
        )
        self.assertEqual(
            studio["AUTH_GATEWAY_URL"],
            "http://127.0.0.1:8081/internal/auth/graphql",
        )

    def test_sso_administration_uses_private_broker_and_separate_provisioning_key(
        self,
    ) -> None:
        services = model("infrastructure/docker/docker-compose.yaml")
        gateway = mapping(services["gateway"]["environment"])
        studio = mapping(services["studio"]["environment"])
        self.assertEqual(gateway["SSO_POLIS_URL"], "http://127.0.0.1:5225")
        self.assertEqual(
            gateway["SSO_POLIS_API_KEY"], studio["AUTH_POLIS_API_KEY"]
        )
        self.assertGreaterEqual(len(text(gateway["SSO_PROVISIONING_KEY"])), 32)

    def test_e2e_pins_the_shipped_tempo_version_and_keeps_its_restart_policy(
        self,
    ) -> None:
        shipped = model("infrastructure/docker/docker-compose.yaml")["tempo"]
        fixture = model("tests/e2e/environment/compose.yaml")["tempo"]
        reference, _, digest = str(fixture["image"]).partition("@")
        shipped_reference, _, shipped_digest = str(shipped["image"]).partition(
            "@"
        )
        self.assertEqual(reference, shipped_reference)
        self.assertRegex(digest, r"^sha256:[0-9a-f]{64}$")
        if shipped_digest:
            self.assertEqual(digest, shipped_digest)
        self.assertEqual(fixture.get("restart"), shipped["restart"])

    def test_shipped_topology_bootstraps_ingress_and_local_roles(self) -> None:
        path = "infrastructure/docker/docker-compose.yaml"
        shipped = model(path)
        for name, service in shipped.items():
            with self.subTest(service=name):
                self.assertTrue(service.get("container_name"))
        self.assertEqual(
            sorted(name for name in shipped if name.startswith("vision")),
            ["vision", "vision-authz-relay", "vision-postgres-admin"],
        )
        configured = model(path, profiles=("vision-local-worker",))
        self.assertEqual(
            strings(configured["vision-worker"]["command"]),
            ["/etc/galadril/vision.json"],
        )
        self.assertNotIn(
            "utils-email-tracker", model(path, profiles=("email-tracking",))
        )
        self.assertNotIn("ray-head", configured)

    def test_e2e_without_email_does_not_inherit_private_worker_keys(
        self,
    ) -> None:
        fixture = model("tests/e2e/environment/compose.yaml")
        self.assertNotIn("utils-email", fixture)
        for name in ("gateway", "scribe"):
            with self.subTest(service=name):
                environment = mapping(fixture[name]["environment"])
                self.assertFalse(environment.get("EXTENSION_SERVICES_FILE"))
                self.assertFalse(environment.get("EXTENSION_SERVICE_KEY_FILE"))
                self.assertNotIn(
                    "/run/galadril-utils/service-key",
                    str(fixture[name].get("volumes", [])),
                )

    def test_e2e_gateway_enables_scribe_only_when_the_scenario_requests_it(
        self,
    ) -> None:
        """Keeps control-plane scenarios independent of the assistant services."""
        for requested, shipped_default, expected in (
            ("", "true", "false"),
            ("true", "false", "true"),
        ):
            with self.subTest(scribe=expected):
                fixture = model(
                    "tests/e2e/environment/compose.yaml",
                    environment={
                        "E2E_SCRIBE_ENABLED": requested,
                        "SCRIBE_ENABLED": shipped_default,
                    },
                )
                gateway = fixture["gateway"]
                environment = mapping(gateway["environment"])
                self.assertEqual(environment["SCRIBE__ENABLED"], expected)
                self.assertNotIn("scribe", mapping(gateway["depends_on"]))
                self.assertIn("mcp", mapping(fixture["scribe"]["depends_on"]))

    def test_vision_uses_shared_loopback_for_private_gol_requests(self) -> None:
        """Keeps both Vision controller roles on Envoy's loopback-only listener."""
        path = "infrastructure/docker/docker-compose.yaml"
        shipped = model(path, profiles=("vision-local-worker",))
        for role in ("vision", "vision-worker"):
            self.assertEqual(shipped[role]["network_mode"], "service:api-proxy")
        config = load_json(ROOT / "infrastructure/docker/vision-ingress.json")
        self.assertEqual(config["gateway_origin"], "http://127.0.0.1:8082")
        self.assertEqual(config["registry_endpoint"], "http://127.0.0.1:50054")

    def test_proxy_settings_and_application_isolation_are_shared(self) -> None:
        shipped = model("infrastructure/docker/docker-compose.yaml")
        fixture = model("tests/e2e/environment/compose.yaml")
        self.assertEqual(
            fixture["postgres"]["command"], shipped["postgres"]["command"]
        )
        for deployment in (shipped, fixture):
            self.assertEqual(
                [name for name in deployment if name.endswith("-proxy")],
                ["api-proxy"],
            )
        for name in ("gateway", "registry", "intake", "scribe"):
            with self.subTest(service=name):
                shipped_dependencies = mapping(
                    shipped[name].get("depends_on", {})
                )
                fixture_dependencies = mapping(
                    fixture[name].get("depends_on", {})
                )
                for dependency, requirement in shipped_dependencies.items():
                    if name == "gateway" and dependency == "searxng":
                        # Fixture tools must not depend on public search engines.
                        self.assertNotIn(dependency, fixture)
                        self.assertNotIn(dependency, fixture_dependencies)
                        continue
                    self.assertEqual(
                        fixture_dependencies[dependency], requirement
                    )
                self.assertNotIn("ports", fixture[name])
                self.assertEqual(
                    fixture[name]["network_mode"], shipped[name]["network_mode"]
                )
                self.assertEqual(fixture[name]["init"], shipped[name]["init"])
                for key in (
                    "image",
                    "command",
                    "user",
                    "read_only",
                    "cap_drop",
                    "security_opt",
                    "init",
                    "stop_grace_period",
                ):
                    self.assertEqual(
                        fixture["api-proxy"][key],
                        shipped["api-proxy"][key],
                    )
                volumes = records(fixture["api-proxy"]["volumes"])
                self.assertEqual(len(volumes), 1)
                self.assertEqual(volumes[0]["target"], "/etc/envoy")
                self.assertEqual(volumes[0]["source"], "e2e-proxy")
                self.assertTrue(volumes[0]["read_only"])
        for service in fixture.values():
            for volume in records(service.get("volumes", [])):
                self.assertNotIn("subpath", mapping(volume.get("volume", {})))
        self.assertEqual(
            mapping(fixture["gateway"]["depends_on"])["spicedb-schema"],
            mapping(shipped["gateway"]["depends_on"])["spicedb-schema"],
        )


if __name__ == "__main__":
    unittest.main()
