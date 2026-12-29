"""Bootstrap contracts protect persistent credentials and disposable development trust."""

from __future__ import annotations

import asyncio
import base64
import fcntl
import io
import json
import os
import shutil
import stat
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from unittest.mock import patch

import jwt
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pydantic import BaseModel, ConfigDict, SecretStr
from rich.console import Console

from infrastructure.dev.galadril_dev.bootstrap import (
    Bootstrap,
    BootstrapError,
    mapping,
    records,
)
from infrastructure.dev.galadril_dev.cli import Arguments, execute, parser
from infrastructure.dev.galadril_dev.identity import certificates

SOURCE = Path(__file__).resolve().parents[2]


class _VaultKeyring(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, hide_input_in_errors=True
    )
    active: str
    keys: dict[str, SecretStr]


def _yaml_mapping(path: Path) -> dict[str, object]:
    return mapping(cast(object, yaml.safe_load(path.read_text())))


def _mapping_at(value: object, *fields: str) -> dict[str, object]:
    for field in fields:
        value = mapping(value)[field]
    return mapping(value)


class ConfigurationMappingTest(unittest.TestCase):
    def test_rejects_non_string_configuration_keys(self) -> None:
        with self.assertRaisesRegex(BootstrapError, "configuration mapping"):
            mapping({123: "invalid key"})


class BootstrapTest(unittest.IsolatedAsyncioTestCase):
    async def test_worker_root_volume_is_selected_by_verified_runtime_revision(
        self,
    ) -> None:
        await self.bootstrap.initialize()
        overlay = _yaml_mapping(self.bootstrap.state / "compose.yaml")
        volumes = mapping(overlay["volumes"])
        name = mapping(volumes["document-worker-root"])["name"]
        assert isinstance(name, str)
        self.assertIn("${DOCUMENT_COMPILER_RUNTIME_REVISION:?", name)
        self.assertIn("${COMPOSE_PROJECT_NAME", name)
        self.assertNotIn("document-compilation-queue", volumes)

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name).resolve()
        for relative in (
            "infrastructure/docker/.env.example",
            "infrastructure/docker/connectors.yaml",
            "infrastructure/envoy/local.yaml",
        ):
            destination = self.root / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(SOURCE / relative, destination)
        self.bootstrap = Bootstrap(self.root)

    def tearDown(self) -> None:
        self.directory.cleanup()

    async def test_proxy_uses_file_owner_for_private_certificate_mounts(
        self,
    ) -> None:
        with (
            patch("os.getuid", return_value=1234),
            patch("os.getgid", return_value=5678),
        ):
            await self.bootstrap.initialize()
        environment = self.bootstrap.environment()
        self.assertEqual(environment["GALADRIL_PROXY_UID"], "1234")
        self.assertEqual(environment["GALADRIL_PROXY_GID"], "5678")
        self.assertEqual(environment["GALADRIL_MCP_UID"], "1234")
        self.assertEqual(environment["GALADRIL_MCP_GID"], "5678")
        self.assertEqual(environment["GALADRIL_INTAKE_UID"], "1234")

    def _install_overlay(self) -> Path:
        root = self.root / ".local"
        root.mkdir(exist_ok=True, mode=0o700)
        overlay = root / "extension-survey.yaml"
        overlay.write_text("services: {mcp: {read_only: true}}\n")
        overlay.chmod(0o600)
        plan = root / "extensions.json"
        plan.write_text(
            json.dumps(
                {
                    "version": 1,
                    "compose": [overlay.name],
                    "credentials": {
                        identifier: {
                            "filename": filename,
                            "variable": variable,
                            "target": target,
                            "fields": fields,
                        }
                        for identifier, filename, variable, target, fields in (
                            (
                                "station-api",
                                "station-key",
                                "SURVEY_CREDENTIALS_FILE",
                                "/run/secrets/station-key",
                                [["API_KEY", "Station token"]],
                            ),
                            (
                                "station-oauth",
                                "station-oauth-key",
                                "SURVEY_OAUTH_FILE",
                                "/run/secrets/station-oauth",
                                [
                                    ["CLIENT_ID", "Station client"],
                                    ["SECRET_KEY", "Station secret"],
                                ],
                            ),
                            (
                                "weather",
                                "weather-key",
                                "WEATHER_API_KEY_FILE",
                                "/run/secrets/weather-key",
                                [["", "Weather token"]],
                            ),
                        )
                    },
                }
            )
        )
        plan.chmod(0o600)
        return overlay

    async def test_private_operator_selection_rejects_replaced_files(
        self,
    ) -> None:
        await self.bootstrap.initialize()
        overlay = self._install_overlay()
        overlay.chmod(0o644)
        with self.assertRaises(BootstrapError):
            self.bootstrap.compose_arguments()
        overlay.unlink()
        overlay.symlink_to(self.root / ".local/extensions.json")
        with self.assertRaises(BootstrapError):
            self.bootstrap.compose_arguments()

    async def test_operator_settings_are_strict_and_confined(self) -> None:
        await self.bootstrap.initialize()
        overlay = self._install_overlay()
        settings = overlay.parent / "extensions.json"
        original = settings.read_text()
        for candidate in (
            original.replace(
                "extension-survey.yaml", "../extension-survey.yaml"
            ),
            original.replace("station-key", "../station-key"),
            original.replace("WEATHER_API_KEY_FILE", "SURVEY_OAUTH_FILE"),
            original.replace("/run/secrets/weather-key", "/etc/passwd"),
            original.replace('"version": 1', '"version": 2'),
        ):
            settings.write_text(candidate)
            with self.assertRaises(BootstrapError):
                self.bootstrap.compose_arguments()
        settings.write_text(original)
        settings.chmod(0o644)
        with self.assertRaises(BootstrapError):
            self.bootstrap.compose_arguments()

    async def test_root_transfers_intake_ownership_without_following_symlinks(
        self,
    ) -> None:
        with (
            patch("os.getuid", return_value=0),
            patch("os.getgid", return_value=0),
            patch("os.chown") as change_owner,
        ):
            await self.bootstrap.initialize()
        self.assertEqual(
            self.bootstrap.environment()["GALADRIL_INTAKE_UID"], "65532"
        )
        change_owner.assert_any_call(
            self.bootstrap.state / "intake.yaml",
            65532,
            65532,
            follow_symlinks=False,
        )
        for operation in change_owner.call_args_list:
            self.assertFalse(operation.kwargs["follow_symlinks"])

    async def test_fresh_clone_creates_private_state_without_static_templates(
        self,
    ) -> None:
        await self.bootstrap.initialize(
            openai_key=SecretStr("synthetic-provider-key")
        )
        state = self.root / ".local/dev"
        self.assertTrue((state / "compose.env").is_file())
        self.assertEqual(
            stat.S_IMODE((state / "compose.env").stat().st_mode), 0o600
        )
        self.assertEqual(stat.S_IMODE(state.stat().st_mode), 0o700)
        env = self.bootstrap.environment()
        self.assertEqual(env["SCRIBE_OPENAI_API_KEY"], "synthetic-provider-key")
        models = mapping(cast(object, json.loads(env["SCRIBE_MODELS"])))
        self.assertEqual(
            mapping(models[env["SCRIBE_DEFAULT_MODEL"]])["provider"], "openai"
        )
        self.assertNotEqual(env["MINIO_ROOT_PASSWORD"], "minioadmin")
        self.assertNotEqual(env["POSTGRES_PASSWORD"], "postgres")
        connectors = _mapping_at(
            _yaml_mapping(state / "connectors.yaml"), "connectors"
        )
        self.assertEqual(
            mapping(connectors["s3"])["secret_key"], env["MINIO_ROOT_PASSWORD"]
        )
        self.assertEqual(
            mapping(connectors["postgres"])["password"],
            env["GALADRIL_APP_PASSWORD"],
        )
        self.assertEqual(
            mapping(connectors["spicedb"])["token"],
            env["SPICEDB_GRPC_PRESHARED_KEY"],
        )
        self.assertFalse((state / "templates").exists())

    async def test_intake_receives_only_storage_and_broker_settings(
        self,
    ) -> None:
        await self.bootstrap.initialize()
        env = self.bootstrap.environment()
        path = Path(env["GALADRIL_INTAKE_CONNECTORS_PATH"])
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        document = _yaml_mapping(path)
        self.assertEqual(set(document), {"registry", "connectors"})
        settings = mapping(document["connectors"])
        self.assertEqual(set(settings), {"s3", "kafka"})
        self.assertEqual(
            mapping(settings["kafka"])["consumer_group"], "galadril-pipeline"
        )
        self.assertEqual(
            mapping(settings["s3"])["bucket_notifications"], "s3-notification"
        )

    async def _external_intake(self) -> Path:
        await self.bootstrap.initialize()
        profile = _yaml_mapping(self.bootstrap.state / "intake.yaml")
        _mapping_at(profile, "connectors", "s3").update(
            access_key="reader", secret_key="synthetic-reader"
        )
        path = self.root / "operator.yaml"
        path.write_text(yaml.safe_dump(profile))
        path.chmod(0o600)
        if os.getuid() == 0:
            os.chown(path, 65532, 65532)
        self.bootstrap.update_environment(
            {"GALADRIL_INTAKE_CONNECTORS_PATH": str(path)}
        )
        return path

    async def test_intake_rejects_untrusted_operator_profiles(self) -> None:
        path = await self._external_intake()
        with patch("os.getuid", return_value=path.stat().st_uid + 1):
            with self.assertRaises(BootstrapError):
                await self.bootstrap.initialize()
        for mode in (0o644, 0o200):
            path.chmod(mode)
            with self.assertRaises(BootstrapError):
                await self.bootstrap.initialize()
        path.chmod(0o600)
        profile = _yaml_mapping(path)
        storage = _mapping_at(profile, "connectors", "s3")
        storage["access_key"] = self.bootstrap.environment()["MINIO_ROOT_USER"]
        path.write_text(yaml.safe_dump(profile))
        with self.assertRaises(BootstrapError):
            await self.bootstrap.initialize()
        storage["access_key"] = "reader"
        mapping(profile["connectors"])["postgres"] = {"user": "other"}
        path.write_text(yaml.safe_dump(profile))
        with self.assertRaises(BootstrapError):
            await self.bootstrap.initialize()
        path.unlink()
        path.symlink_to(self.bootstrap.state / "intake.yaml")
        with self.assertRaises(BootstrapError):
            await self.bootstrap.initialize()
        path.unlink()
        with self.assertRaises(BootstrapError):
            await self.bootstrap.initialize()

    async def test_intake_preserves_private_operator_profile(self) -> None:
        path = await self._external_intake()
        original = path.read_bytes()
        path.chmod(0o400)
        for _ in range(2):
            await self.bootstrap.initialize()
            env = self.bootstrap.environment()
            self.assertEqual(env["GALADRIL_INTAKE_CONNECTORS_PATH"], str(path))
            self.assertEqual(
                env["GALADRIL_INTAKE_UID"], str(path.stat().st_uid)
            )
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o400)
            self.assertNotIn("synthetic-reader", str(env))

    async def test_vision_technical_jobs_receive_only_their_role_settings(
        self,
    ) -> None:
        await self.bootstrap.initialize()
        env = self.bootstrap.environment()
        migration = _mapping_at(
            _yaml_mapping(Path(env["GALADRIL_VISION_POSTGRES_CONFIG_PATH"])),
            "connectors",
        )
        relay = _mapping_at(
            _yaml_mapping(Path(env["GALADRIL_VISION_RELAY_CONFIG_PATH"])),
            "connectors",
        )
        self.assertEqual(set(migration), {"postgres"})
        self.assertEqual(
            set(relay), {"postgres", "spicedb", "kafka", "telemetry"}
        )
        self.assertNotIn("maintenance_password", mapping(migration["postgres"]))
        self.assertNotIn("password", mapping(relay["postgres"]))
        self.assertNotIn("VISION_DATABASE_URL", env)
        self.assertNotIn("vision-local-worker", env["COMPOSE_PROFILES"])

    async def test_document_secrets_use_compiler_formats_and_survive_reinitialization(
        self,
    ) -> None:
        await self.bootstrap.initialize()
        environment = self.bootstrap.environment()
        keyring = _VaultKeyring.model_validate_json(
            environment["GALADRIL_VAULT_KEYS"]
        )
        key = keyring.keys[keyring.active].get_secret_value()
        self.assertEqual(len(base64.b64decode(key, validate=True)), 32)
        vault = environment["PENGOLO_DOCUMENT_VAULT_KEY"]
        self.assertNotEqual(SecretStr(key), SecretStr(vault))
        binding = environment["DOCUMENT_COMPILER_BINDING_KEY"]
        self.assertEqual(len(base64.b64decode(vault, validate=True)), 32)
        self.assertEqual(len(bytes.fromhex(binding)), 32)
        self.assertNotEqual(vault, binding)
        await self.bootstrap.initialize()
        repeated = self.bootstrap.environment()
        self.assertEqual(
            _VaultKeyring.model_validate_json(repeated["GALADRIL_VAULT_KEYS"]),
            keyring,
        )
        self.assertEqual(repeated["PENGOLO_DOCUMENT_VAULT_KEY"], vault)
        self.assertEqual(repeated["DOCUMENT_COMPILER_BINDING_KEY"], binding)

    async def test_reinitialization_preserves_keys_credentials_and_provider_key(
        self,
    ) -> None:
        await self.bootstrap.initialize(
            openai_key=SecretStr("synthetic-provider-key")
        )
        env = self.bootstrap.environment()
        key = (self.root / ".local/dev/identity/gateway/key.pem").read_bytes()
        signer = (self.root / ".local/dev/jwt/signing-key.pem").read_bytes()
        await self.bootstrap.initialize()
        self.assertEqual(self.bootstrap.environment(), env)
        self.assertEqual(
            (self.root / ".local/dev/identity/gateway/key.pem").read_bytes(),
            key,
        )
        self.assertEqual(
            (self.root / ".local/dev/jwt/signing-key.pem").read_bytes(), signer
        )

    async def test_provider_selection_updates_generated_defaults_and_preserves_custom_models(
        self,
    ) -> None:
        await self.bootstrap.initialize()
        local = self.bootstrap.environment()
        self.assertEqual(local["SCRIBE_DEFAULT_MODEL"], "")
        self.assertEqual(cast(object, json.loads(local["SCRIBE_MODELS"])), {})
        await self.bootstrap.initialize(
            openai_key=SecretStr("synthetic-provider-key")
        )
        cloud = self.bootstrap.environment()
        models = cast(object, json.loads(cloud["SCRIBE_MODELS"]))
        self.assertEqual(
            _mapping_at(models, cloud["SCRIBE_DEFAULT_MODEL"])["provider"],
            "openai",
        )
        custom = '{"custom":{"model":"custom","base_url":"http://model/v1"}}'
        self.bootstrap.update_environment(
            {"SCRIBE_MODELS": custom, "SCRIBE_DEFAULT_MODEL": "custom"}
        )
        await self.bootstrap.initialize(
            openai_key=SecretStr("synthetic-replacement-key")
        )
        self.assertEqual(self.bootstrap.environment()["SCRIBE_MODELS"], custom)
        self.assertEqual(
            self.bootstrap.environment()["SCRIBE_DEFAULT_MODEL"], "custom"
        )

    async def test_concurrent_initializations_do_not_rotate_or_mix_identities(
        self,
    ) -> None:
        await asyncio.gather(*(self.bootstrap.initialize() for _ in range(6)))
        state = self.root / ".local/dev/identity"
        ca = x509.load_pem_x509_certificate((state / "ca.pem").read_bytes())
        for name in ("gateway", "registry", "document-compiler"):
            certificate = x509.load_pem_x509_certificate(
                (state / name / "cert.pem").read_bytes()
            )
            certificate.verify_directly_issued_by(ca)

    async def test_environment_updates_share_initialization_lock(self) -> None:
        await self.bootstrap.initialize()
        lock_path = self.bootstrap.state / ".initialize.lock"
        read_environment = self.bootstrap.environment

        def read_with_lock_held(_bootstrap: Bootstrap) -> dict[str, str]:
            with (
                lock_path.open("rb+") as lock,
                self.assertRaises(BlockingIOError),
            ):
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return read_environment()

        with patch.object(Bootstrap, "environment", new=read_with_lock_held):
            await asyncio.gather(
                asyncio.to_thread(
                    self.bootstrap.update_environment, {"EXAMPLE_A": "first"}
                ),
                asyncio.to_thread(
                    self.bootstrap.update_environment, {"EXAMPLE_B": "second"}
                ),
            )

        saved = self.bootstrap.environment()
        self.assertEqual(saved["EXAMPLE_A"], "first")
        self.assertEqual(saved["EXAMPLE_B"], "second")

    async def test_certificate_has_loopback_sans_workload_identity_and_valid_chain(
        self,
    ) -> None:
        await self.bootstrap.initialize()
        state = self.root / ".local/dev/identity"
        ca = x509.load_pem_x509_certificate((state / "ca.pem").read_bytes())
        leaf = x509.load_pem_x509_certificate(
            (state / "gateway/cert.pem").read_bytes()
        )
        leaf.verify_directly_issued_by(ca)
        issuer_key = ca.extensions.get_extension_for_class(
            x509.SubjectKeyIdentifier
        ).value.digest
        leaf_authority = leaf.extensions.get_extension_for_class(
            x509.AuthorityKeyIdentifier
        ).value.key_identifier
        self.assertEqual(leaf_authority, issuer_key)
        san = leaf.extensions.get_extension_for_class(
            x509.SubjectAlternativeName
        ).value
        self.assertIn("localhost", san.get_values_for_type(x509.DNSName))
        self.assertIn(
            "spiffe://galadril/gateway",
            san.get_values_for_type(x509.UniformResourceIdentifier),
        )
        self.assertGreater(leaf.not_valid_after_utc, datetime.now(UTC))
        key = serialization.load_pem_private_key(
            (state / "gateway/key.pem").read_bytes(), password=None
        )
        public_key = leaf.public_key()
        assert isinstance(key, ec.EllipticCurvePrivateKey)
        assert isinstance(public_key, ec.EllipticCurvePublicKey)
        self.assertEqual(
            key.public_key().public_numbers(),
            public_key.public_numbers(),
        )

    async def test_token_is_tenant_scoped_short_lived_and_signer_never_mounted(
        self,
    ) -> None:
        await self.bootstrap.initialize()
        token_path = self.bootstrap.token("existing-user", "existing-tenant")
        state = self.root / ".local/dev"
        jwks = mapping(
            cast(object, json.loads((state / "jwt/jwks.json").read_text()))
        )
        public_jwk = records(jwks["keys"])[0]
        self.assertNotIn("d", public_jwk)
        key = jwt.PyJWK.from_dict(public_jwk)
        claims = mapping(
            cast(
                object,
                jwt.decode(
                    token_path.read_text().strip(),
                    key,
                    algorithms=["ES256"],
                    issuer="https://aeluin.gravitalia.com",
                    audience="galadril",
                ),
            )
        )
        self.assertEqual(claims["tenant_id"], "existing-tenant")
        self.assertEqual(claims["sub"], "existing-user")
        expiration, issued_at = claims["exp"], claims["iat"]
        assert type(expiration) is int and type(issued_at) is int
        self.assertEqual(expiration - issued_at, 900)
        self.assertNotIn("role", claims)
        self.assertEqual(stat.S_IMODE(token_path.stat().st_mode), 0o600)
        compose = (state / "compose.yaml").read_text()
        self.assertNotIn("signing-key.pem", compose)
        self.assertNotIn("token.jwt", compose)
        envoy = (state / "envoy.yaml").read_text()
        self.assertIn("local_development", envoy)
        self.assertIn("remote_jwks", envoy)
        self.assertIn("egress_document_compiler", envoy)

    async def test_existing_development_ca_is_adopted_without_replacing_trust(
        self,
    ) -> None:
        legacy = self.root / ".local/identity"
        certificates(legacy)
        ca, key = (
            (legacy / "ca.pem").read_bytes(),
            (legacy / "ca-key.pem").read_bytes(),
        )
        await self.bootstrap.initialize()
        current = self.root / ".local/dev/identity"
        self.assertEqual((current / "ca.pem").read_bytes(), ca)
        self.assertEqual((current / "ca-key.pem").read_bytes(), key)

    async def test_existing_certificate_for_a_different_ca_key_is_refused(
        self,
    ) -> None:
        await self.bootstrap.initialize()
        identity = self.bootstrap.state / "identity"
        previous_key = (identity / "ca-key.pem").read_bytes()
        other_identity = self.root / "other-identity"
        await asyncio.to_thread(certificates, other_identity)
        other_certificate = (other_identity / "ca.pem").read_bytes()
        (identity / "ca.pem").write_bytes(other_certificate)

        with self.assertRaisesRegex(
            BootstrapError, "CA certificate does not match its key"
        ):
            await self.bootstrap.initialize()

        self.assertEqual((identity / "ca-key.pem").read_bytes(), previous_key)
        self.assertEqual((identity / "ca.pem").read_bytes(), other_certificate)

    async def test_tls_revision_changes_on_renewal_and_restarts_consumers(
        self,
    ) -> None:
        await self.bootstrap.initialize()
        first = self.bootstrap.environment()["GALADRIL_TLS_REVISION"]
        certificates(self.root / ".local/dev/identity", renew=True)
        await self.bootstrap.initialize()
        self.assertNotEqual(
            self.bootstrap.environment()["GALADRIL_TLS_REVISION"], first
        )
        self.assertIn(
            "GALADRIL_TLS_REVISION",
            (self.root / ".local/dev/compose.yaml").read_text(),
        )

    async def test_import_uses_legacy_durable_defaults_instead_of_rotating_volumes(
        self,
    ) -> None:
        source = self.root / "legacy.env"
        source.write_text("AUTH_SESSION_SECRET=existing-session\n")
        await self.bootstrap.initialize(import_env=source)
        values = self.bootstrap.environment()
        self.assertEqual(values["POSTGRES_PASSWORD"], "postgres")
        self.assertEqual(values["MINIO_ROOT_PASSWORD"], "minioadmin")
        self.assertEqual(values["GALADRIL_APP_PASSWORD"], "galadril_app")

    async def test_envoy_any_requirement_uses_the_protobuf_object_shape(
        self,
    ) -> None:
        await self.bootstrap.initialize()
        config = _yaml_mapping(self.root / ".local/dev/envoy.yaml")
        resources = mapping(config["static_resources"])
        matched = False

        for listener in records(resources["listeners"]):
            for chain in records(listener["filter_chains"]):
                for network_filter in records(chain["filters"]):
                    manager = mapping(network_filter["typed_config"])
                    for item in records(manager.get("http_filters", [])):
                        if item["name"] != "envoy.filters.http.jwt_authn":
                            continue

                        auth_filter = mapping(item["typed_config"])
                        providers = mapping(auth_filter["providers"])
                        for rule in records(auth_filter["rules"]):
                            requirements = mapping(rule["requires"])
                            if "workspace" in providers:
                                self.assertEqual(
                                    requirements, {"provider_name": "workspace"}
                                )
                                continue

                            alternative = mapping(requirements["requires_any"])
                            self.assertEqual(
                                len(records(alternative["requirements"])), 2
                            )
                            matched = True
        self.assertTrue(matched)

    async def test_explicit_import_updates_credentials_without_rotating_managed_keys(
        self,
    ) -> None:
        await self.bootstrap.initialize()
        original = self.bootstrap.environment()[
            "DOCUMENT_COMPILER_S3_SECRET_KEY"
        ]
        source = self.root / "adopt.env"
        source.write_text("POSTGRES_PASSWORD=existing-database-password\n")
        await self.bootstrap.initialize(import_env=source)
        self.assertEqual(
            self.bootstrap.environment()["POSTGRES_PASSWORD"],
            "existing-database-password",
        )
        self.assertEqual(
            self.bootstrap.environment()["DOCUMENT_COMPILER_S3_SECRET_KEY"],
            original,
        )

    async def test_imported_credentials_are_preserved_without_executing_dotenv(
        self,
    ) -> None:
        imported = self.root / "existing.env"
        marker = self.root / "must-not-exist"
        imported.write_text(
            f'MINIO_ROOT_PASSWORD="$(touch {marker})"\nPOSTGRES_PASSWORD=existing-db\nAUTH_SESSION_SECRET=existing-session\n'
        )
        await self.bootstrap.initialize(import_env=imported)
        env = self.bootstrap.environment()
        self.assertEqual(env["POSTGRES_PASSWORD"], "existing-db")
        self.assertEqual(env["AUTH_SESSION_SECRET"], "existing-session")
        self.assertEqual(env["MINIO_ROOT_PASSWORD"], f"$(touch {marker})")
        self.assertFalse(marker.exists())

    async def test_symlinked_state_is_rejected_without_writing_outside_repo(
        self,
    ) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        (self.root / ".local").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(BootstrapError):
            await self.bootstrap.initialize()
        self.assertEqual(list(outside.iterdir()), [])

    async def test_symlinked_private_file_is_never_replaced(self) -> None:
        await self.bootstrap.initialize()
        target = self.root / "unrelated"
        target.write_text("preserve")
        env = self.root / ".local/dev/compose.env"
        env.unlink()
        env.symlink_to(target)
        with self.assertRaises(BootstrapError):
            await self.bootstrap.initialize()
        self.assertEqual(target.read_text(), "preserve")

    async def test_public_tunnel_origin_keeps_local_issuer_separate(
        self,
    ) -> None:
        await self.bootstrap.initialize()
        self.bootstrap.update_environment(
            {"GALADRIL_DEV_PUBLIC_ORIGIN": "https://galadril.example"}
        )
        await self.bootstrap.initialize()
        self.assertEqual(
            self.bootstrap.environment()["AUTH_PUBLIC_ORIGIN"],
            "https://galadril.example",
        )
        self.assertEqual(
            self.bootstrap.environment()["AUTH_ISSUER"],
            "https://galadril.example/",
        )
        config = _yaml_mapping(self.bootstrap.state / "envoy.yaml")
        resources = mapping(config["static_resources"])
        listeners = records(resources["listeners"])
        tools = next(
            item for item in listeners if item["name"] == "egress_tools"
        )
        tools_chain = records(tools["filter_chains"])[0]
        tools_filter = records(tools_chain["filters"])[0]
        tools_manager = mapping(tools_filter["typed_config"])
        workspace_filter = next(
            item
            for item in records(tools_manager["http_filters"])
            if item["name"] == "envoy.filters.http.jwt_authn"
        )
        workspace_providers = _mapping_at(
            workspace_filter, "typed_config", "providers"
        )
        self.assertEqual(set(workspace_providers), {"workspace"})
        self.assertEqual(
            mapping(workspace_providers["workspace"])["issuer"],
            "https://galadril.example/",
        )

        listener = next(
            item for item in listeners if item["name"] == "cloudflare_app"
        )
        self.assertEqual(
            mapping(listener["address"])["socket_address"],
            {"address": "127.0.0.1", "port_value": 8099},
        )
        chain = records(listener["filter_chains"])[0]
        self.assertNotIn("transport_socket", chain)
        network_filter = records(chain["filters"])[0]
        manager = mapping(network_filter["typed_config"])
        route = mapping(manager["route_config"])
        self.assertEqual(
            records(route["virtual_hosts"])[0]["domains"],
            ["galadril.example"],
        )
        jwt_filter = next(
            item
            for item in records(manager["http_filters"])
            if item["name"] == "envoy.filters.http.jwt_authn"
        )
        providers = _mapping_at(jwt_filter, "typed_config", "providers")
        self.assertEqual(
            mapping(providers["identity"])["issuer"],
            "https://galadril.example/",
        )
        self.assertEqual(
            mapping(providers["local_development"])["issuer"],
            "https://aeluin.gravitalia.com",
        )

        overlay = _yaml_mapping(self.bootstrap.state / "compose.yaml")
        services = mapping(overlay["services"])
        self.assertEqual(
            _mapping_at(services, "hydra", "environment")["URLS_SELF_ISSUER"],
            "https://galadril.example/",
        )
        self.assertEqual(
            _mapping_at(services, "studio", "environment")["AUTH_ISSUER"],
            "https://galadril.example/",
        )

    async def test_configured_tunnel_reuses_connector_without_email_tracking(
        self,
    ) -> None:
        token = self.root / ".local/cloudflared-token"
        token.parent.mkdir(parents=True, exist_ok=True)
        token.write_text("synthetic-tunnel-token")
        token.chmod(0o600)
        await self.bootstrap.initialize()
        args = self.bootstrap.compose_arguments()
        self.assertIn("tunnel", args)
        self.assertNotIn("email-tracking", args)
        self.assertEqual(
            self.bootstrap.environment()["GALADRIL_TUNNEL_TOKEN_FILE"],
            str(token),
        )
        self.assertNotIn("synthetic-tunnel-token", " ".join(args))

    async def test_configured_mcp_is_included_without_exposing_credentials(
        self,
    ) -> None:
        await self.bootstrap.initialize()
        overlay = self.root / ".local/extension-survey.yaml"
        for name in ("station-key", "station-oauth-key"):
            secret = self.root / ".local" / name
            secret.write_text("synthetic-secret")
            secret.chmod(0o600)
        await self.bootstrap.initialize()
        self.assertNotIn(str(overlay), self.bootstrap.compose_arguments())
        self._install_overlay()
        await self.bootstrap.initialize()
        args = self.bootstrap.compose_arguments()
        self.assertIn(str(overlay), args)
        self.assertNotIn("synthetic-secret", " ".join(args))

    async def test_each_operator_credential_file_is_optional_and_mounted_independently(
        self,
    ) -> None:
        self._install_overlay()
        for filename, variable, target in (
            (
                "station-key",
                "SURVEY_CREDENTIALS_FILE",
                "/run/secrets/station-key",
            ),
            (
                "station-oauth-key",
                "SURVEY_OAUTH_FILE",
                "/run/secrets/station-oauth",
            ),
            (
                "weather-key",
                "WEATHER_API_KEY_FILE",
                "/run/secrets/weather-key",
            ),
        ):
            await self.bootstrap.initialize()
            source = self.root / ".local" / filename
            source.write_text("synthetic-private-credential")
            source.chmod(0o600)
            await self.bootstrap.initialize()
            overlay = _yaml_mapping(self.bootstrap.state / "compose.yaml")
            service = _mapping_at(overlay, "services", "mcp")
            self.assertEqual(service["environment"], {variable: target})
            self.assertEqual(
                [volume["target"] for volume in records(service["volumes"])],
                [target],
            )
            self.assertNotIn("synthetic-private-credential", str(overlay))
            revision = mapping(service["labels"])[
                "galadril.dev/mcp-credentials-revision"
            ]
            source.chmod(0o644)
            await self.bootstrap.initialize()
            overlay = _yaml_mapping(self.bootstrap.state / "compose.yaml")
            self.assertNotIn("volumes", _mapping_at(overlay, "services", "mcp"))
            source.chmod(0o600)
            source.write_text("rotated-private-credential")
            await self.bootstrap.initialize()
            overlay = _yaml_mapping(self.bootstrap.state / "compose.yaml")
            self.assertNotEqual(
                revision,
                _mapping_at(overlay, "services", "mcp", "labels")[
                    "galadril.dev/mcp-credentials-revision"
                ],
            )
            source.unlink()

    async def test_mcp_keys_menu_saves_selected_credentials_privately(
        self,
    ) -> None:
        self._install_overlay()
        output = io.StringIO()
        with (
            patch("sys.stdin.isatty", return_value=True),
            patch(
                "rich.prompt.Prompt.ask",
                side_effect=["station-oauth", "weather", "done"],
            ),
            patch(
                "getpass.getpass",
                side_effect=["fixture-id", "fixture-secret", "ljk_fixture"],
            ),
        ):
            await execute(
                parser().parse_args(
                    ["mcp-keys", "--root", str(self.root)],
                    namespace=Arguments(),
                ),
                Console(file=output),
            )
        for name, expected in (
            (
                "station-oauth-key",
                "CLIENT_ID=fixture-id\nSECRET_KEY=fixture-secret\n",
            ),
            ("weather-key", "ljk_fixture\n"),
        ):
            path = self.root / ".local" / name
            self.assertEqual(path.read_text(), expected)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertNotIn(expected.strip(), output.getvalue())

    async def test_cli_compose_arguments_use_managed_state_and_compiler_profile(
        self,
    ) -> None:
        await self.bootstrap.initialize()
        args = self.bootstrap.compose_arguments()
        self.assertIn("--env-file", args)
        self.assertIn(str(self.root / ".local/dev/compose.env"), args)
        self.assertIn(
            str(self.root / "infrastructure/docker/document-compiler.yaml"),
            args,
        )
        self.assertIn("document-compiler", args)
        self.assertNotIn(".local/nuxt-dev-envoy.yaml", args)
        self.assertNotIn("--insecure", args)
        self.assertNotIn("--volumes", args)


if __name__ == "__main__":
    unittest.main()
