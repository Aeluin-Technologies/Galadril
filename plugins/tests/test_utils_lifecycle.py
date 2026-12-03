"""Worker startup validates private settings and owns cooperative shutdown."""

import base64
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from socketserver import BaseRequestHandler, TCPServer
from unittest.mock import patch

from galadril_plugins.utils.service import Worker
from galadril_plugins.utils.store import MailError


def _worker_environment(directory: Path) -> dict[str, str]:
    (directory / "key").write_text("k" * 48)
    (directory / "keys").write_text(
        json.dumps(
            {
                "active": "v1",
                "keys": {"v1": base64.b64encode(b"x" * 32).decode("ascii")},
            }
        )
    )
    return {
        "UTILS_DATABASE_PATH": str(directory / "mail.db"),
        "UTILS_KEYRING_FILE": str(directory / "keys"),
        "UTILS_SERVICE_KEY_FILE": str(directory / "key"),
        "UTILS_SCRIBE_URL": "http://scribe",
        "UTILS_GATEWAY_URL": "http://gateway",
    }


def _ingestion_configuration(tenant: str, token_file: str | list[str]) -> str:
    return json.dumps(
        {
            "tenant": {
                "settings": {
                    "gateway_url": "http://gateway/graphql",
                    "storage_origins": ["http://storage"],
                    "tenant_id": tenant,
                    "subject": "utils",
                    "group_id": "mail",
                },
                "token_file": token_file,
            }
        }
    )


class Lifecycle(unittest.TestCase):
    def test_invalid_configuration_is_rejected_before_opening_database(
        self,
    ) -> None:
        cases = (
            (
                "UTILS_KEYRING_FILE",
                '{"active": "v1", "keys": {"v1": {}}}',
                "Invalid encryption keyring",
            ),
            (
                "UTILS_KEYRING_FILE",
                '{"active": "v1", "keys": {"v1": "invalid base64"}}',
                "Invalid encryption keyring",
            ),
            (
                "UTILS_OAUTH_CLIENTS_FILE",
                '{"google":{"client_id":"id","client_secret":{},"redirect_uri":"https://example.test/settings/email"}}',
                "Invalid OAuth client configuration",
            ),
            (
                "UTILS_INGESTION_FILE",
                _ingestion_configuration("tenant", []),
                "Invalid ingestion configuration",
            ),
            (
                "UTILS_INGESTION_FILE",
                _ingestion_configuration("other", "token"),
                "Ingestion tenant mismatch",
            ),
        )
        for variable, raw, message in cases:
            with (
                self.subTest(variable=variable),
                tempfile.TemporaryDirectory() as temporary,
            ):
                directory = Path(temporary)
                environment = _worker_environment(directory)
                config = directory / "invalid"
                config.write_text(raw)
                environment[variable] = str(config)

                with self.assertRaisesRegex(MailError, f"^{message}$"):
                    _ = Worker(environment)

                self.assertFalse(
                    Path(environment["UTILS_DATABASE_PATH"]).exists()
                )

    def test_sigterm_releases_http_server_and_database_without_timeout(
        self,
    ) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            patch.dict(
                os.environ,
                {
                    "http_proxy": "http://127.0.0.1:1",
                    "https_proxy": "http://127.0.0.1:1",
                    "no_proxy": "",
                    "NO_PROXY": "",
                },
            ),
        ):
            directory = Path(temporary)
            oauth = directory / "oauth"
            oauth.write_text(
                json.dumps(
                    {
                        "google": {
                            "client_id": "id",
                            "client_secret": "fixture",
                            "redirect_uri": "https://example.test/settings/email",
                        }
                    }
                )
            )
            ingestion = directory / "ingestion"
            ingestion.write_text(
                _ingestion_configuration("tenant", str(directory / "token"))
            )

            with TCPServer(("127.0.0.1", 0), BaseRequestHandler) as reservation:
                port = reservation.server_address[1]

            environment = {
                **{
                    name: value
                    for name, value in os.environ.items()
                    if not name.startswith("UTILS_")
                },
                **_worker_environment(directory),
                "PYTHONPATH": os.pathsep.join(sys.path),
                "UTILS_HOST": "127.0.0.1",
                "UTILS_PORT": str(port),
                "UTILS_OAUTH_CLIENTS_FILE": str(oauth),
                "UTILS_INGESTION_FILE": str(ingestion),
            }
            code = "import asyncio,os,signal\nfrom galadril_plugins.utils.service import Worker\nasync def run():\n stop=asyncio.Event()\n asyncio.get_running_loop().add_signal_handler(signal.SIGTERM,stop.set)\n await Worker(os.environ).run(stop)\nasyncio.run(run())"
            process = subprocess.Popen(
                [sys.executable, "-c", code],
                env=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            try:
                # Cold imports on CI have a separate budget from graceful shutdown.
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        _, errors = process.communicate(timeout=5)
                        self.fail(
                            f"Email service exited before readiness ({process.returncode}):\n"
                            + errors.decode(errors="replace")
                        )
                    try:
                        with closing(
                            HTTPConnection("127.0.0.1", port, timeout=0.2)
                        ) as probe:
                            probe.request("GET", "/healthz")
                            with probe.getresponse() as response:
                                if response.status == 200:
                                    break
                    except OSError:
                        time.sleep(0.05)
                else:
                    process.kill()
                    _, errors = process.communicate(timeout=5)
                    self.fail(
                        "Email service did not become ready:\n"
                        + errors.decode(errors="replace")
                    )
                process.send_signal(signal.SIGTERM)
                try:
                    process.communicate(timeout=4)
                except subprocess.TimeoutExpired:
                    self.fail("Mail server replaced the worker signal handler")
                self.assertEqual(process.returncode, 0)
            finally:
                if process.poll() is None:
                    process.kill()
                process.communicate(timeout=5)


if __name__ == "__main__":
    unittest.main()
