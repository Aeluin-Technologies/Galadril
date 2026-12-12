"""Runs Chromium against Nuxt and Ory with output paths owned by the Bazel runner."""

from __future__ import annotations

import io
import os
import sys
import tarfile
import unittest
from pathlib import Path
from typing import Protocol, TypeGuard

from infrastructure.auth.tests.test_sso import (
    ECHO,
    NODE,
    SsoIntegrationTest,
    archive,
)

PLAYWRIGHT = "mcr.microsoft.com/playwright:v1.64.1-noble@sha256:47b510dd9230bf0b9bfc9b20102241e577ea7a99334ab4c3ca19f19770e9b8ea"
SUITE = Path(__file__).with_name("dashboard")
WORKSPACE = Path(__file__).parents[2]
FRONTEND_FIXTURES = (
    "front/dashboard/tests/email-profile.spec.ts",
    "front/dashboard/tests/email-ui.spec.ts",
    "front/dashboard/tests/extension-fixture.ts",
    "front/dashboard/tests/extension-ui.spec.ts",
    "front/dashboard/tests/graphql-fixture.ts",
    "front/dashboard/tests/marketplace.spec.ts",
    "front/dashboard/shared/records.ts",
    "front/testing/browser-test.ts",
    "front/testing/coverage-report.ts",
    "front/testing/browser-profile.ts",
)
UTILS_MANIFEST = "plugins/utils/src/galadril_plugins/utils/plugin.json"
ACTORS = (
    "auth",
    "pengolo",
    "pengolo-interactive",
    "pengolo-models",
    "pengolo-history",
    "member",
    "people",
    "provider",
    "permissions",
    "mobile",
    "enable-passkey",
    "guided-permissions",
    "admin-errors",
    "people-refresh",
    "people-pagination",
    "session-renewal",
    "session-restoration",
)


_BROWSER_OUTPUT_LIMIT = 64 * 1024


class _ArchiveDestination(Protocol):
    def put_archive(self, path: str, data: bytes) -> bool: ...


class _DockerExec(Protocol):
    def exec_create(
        self, container: str, cmd: list[str], *, workdir: str
    ) -> object: ...


def _is_mapping(value: object) -> TypeGuard[dict[object, object]]:
    return isinstance(value, dict)


def _docker_field(value: object, key: str) -> object:
    if not _is_mapping(value):
        raise RuntimeError(f"Docker did not return an object containing {key}")
    return value.get(key)


def _stage_fixture(
    container: _ArchiveDestination, files: dict[str, bytes]
) -> None:
    if not container.put_archive("/tmp", archive(files)):
        raise RuntimeError("Docker refused to stage the dashboard fixture")


def _create_browser_exec(
    api: _DockerExec, container_id: str | None, argv: list[str]
) -> str:
    if not container_id:
        raise RuntimeError("Docker did not return a browser container ID")

    execution = api.exec_create(container_id, argv, workdir="/tmp/suite")
    identifier = _docker_field(execution, "Id")
    if not isinstance(identifier, str) or not identifier:
        raise RuntimeError("Docker did not return a browser execution ID")
    return identifier


class DashboardBrowserTest(SsoIntegrationTest):
    origin_host = "localhost"

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        for actor in ACTORS:
            user = "browser-" + actor
            identity = cls.private_request(
                "http://127.0.0.1:4434/admin/identities",
                {
                    "schema_id": "local",
                    "traits": {"email": user + "@demo.invalid"},
                    "metadata_admin": {
                        "galadril": {"tenant_id": "demo", "user_id": user}
                    },
                    "credentials": {
                        "password": {
                            "config": {
                                "password": "OnlyForBrowserIntegration-9347!"
                            }
                        }
                    },
                },
            )
            identity_id = identity["id"]
            if not isinstance(identity_id, str) or not identity_id:
                raise RuntimeError(
                    "The test identity service did not return a user ID"
                )
            subject = identity_id.replace("'", "''")
            cls.sql(
                f"INSERT INTO iam_users(tenant_id,user_id) VALUES('demo','{user}');"
                "INSERT INTO iam_external_identities(tenant_id,connection_id,external_subject,user_id) "
                f"VALUES('demo','kratos','{subject}','{user}');"
            )
        for container in cls.containers:
            if (
                _docker_field(_docker_field(container.attrs, "Config"), "Image")
                == ECHO
            ):
                container.stop(timeout=5)
        backend = cls.create(
            NODE,
            command=["/tmp/gateway-fixture.ts"],
            network_mode=f"container:{cls.proxy.id}",
        )
        _stage_fixture(
            backend,
            {
                filename: (SUITE / filename).read_bytes()
                for filename in ("gateway-fixture.ts", "wire.ts")
            },
        )
        backend.start()

    def test_compiled_dashboard_in_chromium(self) -> None:
        self.docker.images.pull(PLAYWRIGHT)
        browser = self.create(
            PLAYWRIGHT,
            command=["sleep", "infinity"],
            network_mode="host",
            extra_hosts={"host.docker.internal": "host-gateway"},
            shm_size="1g",
            environment={
                "GALADRIL_TEST_ORIGIN": self.origin,
                "NODE_EXTRA_CA_CERTS": "/tmp/test-ca.pem",
                "CI": "true",
            },
        )
        _stage_fixture(
            browser,
            {
                **{
                    "suite/" + path.name: path.read_bytes()
                    for path in SUITE.iterdir()
                    if path.is_file()
                },
                # Preserve the imports shared with the Bazel browser tests.
                **{
                    "suite/" + path: (WORKSPACE / path).read_bytes()
                    for path in FRONTEND_FIXTURES
                },
                "suite/utils-manifest.json": (
                    WORKSPACE / UTILS_MANIFEST
                ).read_bytes(),
                "test-ca.pem": self.files["identity/hydra/ca.pem"],
            },
        )
        browser.start()
        setup = browser.exec_run(
            [
                "bash",
                "-euc",
                "\n".join(
                    (
                        "command -v certutil >/dev/null || (apt-get update -qq && apt-get install -y -qq --no-install-recommends libnss3-tools)",
                        "mkdir -p /root/.pki/nssdb /tmp/results",
                        "certutil -N -d sql:/root/.pki/nssdb --empty-password",
                        "npm ci --ignore-scripts --no-audit --no-fund",
                        "npx --no-install tsc --noEmit",
                        "node certificate-check.ts",
                        "certutil -A -d sql:/root/.pki/nssdb -n galadril-test -t 'C,,' -i /tmp/test-ca.pem",
                    )
                ),
            ],
            workdir="/tmp/suite",
        )
        setup_output = setup.output
        if not isinstance(setup_output, bytes):
            raise RuntimeError(
                "Docker unexpectedly streamed browser setup output"
            )
        self.assertEqual(
            setup.exit_code, 0, setup_output.decode(errors="replace")
        )
        print(
            "Chromium rejected untrusted TLS before explicit fixture CA trust."
        )
        execution_id = _create_browser_exec(
            self.docker.api,
            browser.id,
            ["npx", "--no-install", "playwright", "test"]
            + (
                ["--grep", os.environ["GALADRIL_BROWSER_GREP"]]
                if "GALADRIL_BROWSER_GREP" in os.environ
                else []
            ),
        )
        # Stream progress so Bazel timeouts retain the last failing browser scenario.
        browser_output = bytearray()
        for chunk in self.docker.api.exec_start(execution_id, stream=True):
            browser_output.extend(chunk[-_BROWSER_OUTPUT_LIMIT:])
            del browser_output[:-_BROWSER_OUTPUT_LIMIT]
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()

        status = _docker_field(
            self.docker.api.exec_inspect(execution_id), "ExitCode"
        )
        if type(status) is not int:
            raise RuntimeError(
                "Docker did not report a browser execution exit code"
            )
        output = Path(
            os.environ.get("TEST_UNDECLARED_OUTPUTS_DIR", self.directory.name)
        )
        output.mkdir(parents=True, exist_ok=True)
        chunks, _metadata = browser.get_archive("/tmp/results")
        with tarfile.open(fileobj=io.BytesIO(b"".join(chunks))) as artifacts:
            artifacts.extractall(output, filter="data")
        xml_output = os.environ.get("XML_OUTPUT_FILE")
        junit = output / "results/junit.xml"
        if xml_output and junit.is_file():
            Path(xml_output).write_bytes(junit.read_bytes())
        self.assertEqual(status, 0, browser_output.decode(errors="replace"))
        if xml_output:
            self.assertTrue(
                junit.is_file(),
                "Browser run succeeded without producing JUnit output",
            )


class DashboardTransportTest(unittest.TestCase):
    def test_refused_fixture_upload_fails_before_container_execution(
        self,
    ) -> None:
        class RefusingArchive:
            def put_archive(self, path: str, data: bytes) -> bool:
                return False

        with self.assertRaisesRegex(RuntimeError, "refused to stage"):
            _stage_fixture(RefusingArchive(), {"fixture.txt": b"fixture"})

    def test_browser_execution_requires_a_daemon_identifier(self) -> None:
        class MissingExecution:
            def exec_create(
                self, container: str, cmd: list[str], *, workdir: str
            ) -> object:
                return {"Id": None}

        with self.assertRaisesRegex(RuntimeError, "browser execution ID"):
            _create_browser_exec(
                MissingExecution(), "fixture-container", ["true"]
            )


def load_tests(
    _loader: unittest.TestLoader,
    _tests: unittest.TestSuite,
    _pattern: str | None,
) -> unittest.TestSuite:
    return unittest.TestSuite(
        [
            _loader.loadTestsFromTestCase(DashboardTransportTest),
            DashboardBrowserTest("test_compiled_dashboard_in_chromium"),
        ]
    )


if __name__ == "__main__":
    unittest.main()
