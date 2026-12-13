"""Worker startup validates private settings and owns cooperative shutdown."""

import asyncio
import base64
import fcntl
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager, closing
from http.client import HTTPConnection
from pathlib import Path
from socketserver import BaseRequestHandler, TCPServer
from unittest.mock import patch

import httpx
from galadril_plugins.utils.connectors.transport import MailTransport
from galadril_plugins.utils.directory.contacts import (
    ContactPage,
    ZimbraDirectory,
)
from galadril_plugins.utils.models import (
    ConnectionInput,
    Credentials,
    Principal,
)
from galadril_plugins.utils.service import MailService, Operation, Worker
from galadril_plugins.utils.store import MailError, MailStore


class _CredentialCountingStore(MailStore):
    def __init__(self, path: Path) -> None:
        super().__init__(path, {"v1": b"x" * 32}, "v1")
        self.credential_reads = 0

    def decrypt(
        self, tenant: str, identifier: str, purpose: str, value: str
    ) -> bytes:
        if purpose == "credentials":
            self.credential_reads += 1
        return super().decrypt(tenant, identifier, purpose, value)


class _DirectoryFixture(ZimbraDirectory):
    def __init__(self) -> None:
        super().__init__(providers={"example.org": "directory.example.org"})
        self.searches = 0

    def search(
        self, address: str, credentials: Credentials, query: str
    ) -> ContactPage:
        self.searches += 1
        return ContactPage(items=())


class AccountPreflight(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = _CredentialCountingStore(Path(directory.name) / "mail.db")
        self.directory = _DirectoryFixture()
        self.service = MailService(
            self.store,
            MailTransport(),
            "k" * 48,
            "http://scribe",
            {},
            contacts=self.directory,
        )
        self.owner = Principal(tenant="tenant", user="owner")
        self.reader = Principal(tenant="tenant", user="reader")
        created = self.store.create(
            self.owner,
            ConnectionInput(
                name="Office",
                address="owner@example.org",
                imap_host="imap.example.org",
                smtp_host="smtp.example.org",
            ),
            Credentials.model_validate(
                {"username": "fixture", "password": "fixture"}
            ),
        )
        account = created["id"]
        if not isinstance(account, str):
            self.fail("New mailbox has no account identifier")
        self.account = account
        self.store.grant(self.owner, self.account, self.reader.user, ("read",))

    async def test_preflight_leaves_credentials_to_the_directory_operation(
        self,
    ) -> None:
        drafts = Operation(operation="drafts", account=self.account)
        outsider = Principal(tenant="other", user=self.reader.user)
        with self.assertRaisesRegex(MailError, "^FORBIDDEN$"):
            _ = await self.service.operate(outsider, drafts)
        with self.assertRaisesRegex(MailError, "^FORBIDDEN$"):
            _ = await self.service.search_contacts(
                outsider, "Lee", self.account
            )
        self.assertEqual(self.store.credential_reads, 0)
        self.assertEqual(self.directory.searches, 0)

        self.assertEqual(await self.service.operate(self.reader, drafts), [])
        before_directory = self.store.credential_reads
        page = await self.service.search_contacts(
            self.reader, "Lee", self.account
        )
        self.assertFalse(page.incomplete)
        self.assertEqual(self.directory.searches, 1)
        self.assertEqual(
            (before_directory, self.store.credential_reads - before_directory),
            (0, 1),
        )

    async def test_mailbox_revocation_is_rechecked_after_admission(
        self,
    ) -> None:
        requested = asyncio.Event()
        account_lock = self.service.lock(self.owner, self.account)

        def lock(
            _service: MailService, actor: Principal, identifier: str
        ) -> asyncio.Lock:
            self.assertEqual((actor, identifier), (self.reader, self.account))
            requested.set()
            return account_lock

        async with account_lock:
            with patch.object(MailService, "lock", new=lock):
                retrieval = asyncio.create_task(
                    self.service.operate(
                        self.reader,
                        Operation(operation="drafts", account=self.account),
                    )
                )
                await asyncio.wait_for(requested.wait(), timeout=2)
                await asyncio.to_thread(
                    self.store.grant,
                    self.owner,
                    self.account,
                    self.reader.user,
                    (),
                )
        with self.assertRaisesRegex(MailError, "^FORBIDDEN$"):
            _ = await retrieval
        self.assertEqual(self.store.credential_reads, 0)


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


class _ControlledServer:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.should_exit = False
        self.stopped = asyncio.Event()

    async def serve(self) -> None:
        self.started.set()
        await self.stopped.wait()


class WorkerResources(unittest.IsolatedAsyncioTestCase):
    async def test_competing_worker_does_not_open_database(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            environment = _worker_environment(directory)

            with (directory / "mail.lock").open("a") as owner:
                fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaisesRegex(
                    MailError, "^Another mail service owns this database$"
                ):
                    _ = Worker(environment)
                self.assertFalse(
                    Path(environment["UTILS_DATABASE_PATH"]).exists()
                )

    async def test_failed_service_construction_releases_database_lock(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            environment = _worker_environment(directory)
            Path(environment["UTILS_SERVICE_KEY_FILE"]).write_text("short")

            try:
                _ = Worker(environment)
            except MailError as error:
                self.assertEqual(
                    str(error), "Email service requires a private service key"
                )
                with (directory / "mail.lock").open("a") as competing:
                    fcntl.flock(competing, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                self.fail("Worker accepted an invalid service key")

    async def test_early_server_exit_stops_worker(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            worker = Worker(_worker_environment(Path(temporary)))
            server = _ControlledServer()
            server.stopped.set()
            stop = asyncio.Event()

            with (
                patch(
                    "galadril_plugins.utils.service.uvicorn.Server",
                    return_value=server,
                ),
                self.assertRaisesRegex(
                    RuntimeError, "^Utils HTTP server stopped before shutdown$"
                ),
            ):
                await asyncio.wait_for(worker.run(stop), timeout=1)

            self.assertTrue(stop.is_set())

    async def test_server_setup_failure_releases_database_lock(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            worker = Worker(_worker_environment(directory))

            with (
                patch(
                    "galadril_plugins.utils.service.uvicorn.Config",
                    side_effect=RuntimeError("server setup failed"),
                ),
                self.assertRaisesRegex(RuntimeError, "^server setup failed$"),
            ):
                await worker.run(asyncio.Event())

            with (directory / "mail.lock").open("a") as competing:
                fcntl.flock(competing, fcntl.LOCK_EX | fcntl.LOCK_NB)

    async def test_running_worker_shares_and_closes_http_client(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            environment = _worker_environment(directory)
            ingestion = directory / "ingestion"
            ingestion.write_text(
                _ingestion_configuration("tenant", str(directory / "token"))
            )
            environment["UTILS_INGESTION_FILE"] = str(ingestion)

            worker = Worker(environment)
            server = _ControlledServer()
            stop = asyncio.Event()
            with patch(
                "galadril_plugins.utils.service.uvicorn.Server",
                return_value=server,
            ):
                async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
                    _ = tasks.create_task(worker.run(stop))
                    await server.started.wait()
                    async with (
                        worker.service.http() as first,
                        worker.service.http() as second,
                    ):
                        self.assertIs(first, second)
                        self.assertFalse(first.is_closed)
                    stop.set()
                    server.stopped.set()

            self.assertTrue(server.should_exit)
            self.assertTrue(first.is_closed)


class _GatewayResponseStream(httpx.AsyncByteStream):
    def __init__(
        self,
        chunks: tuple[bytes, ...],
        *,
        status: int = 200,
        encoding: str = "identity",
    ) -> None:
        self.chunks = chunks
        self.status = status
        self.encoding = encoding
        self.bytes_read = 0
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for block in self.chunks:
            self.bytes_read += len(block)
            yield block

    async def aclose(self) -> None:
        self.closed = True

    def respond(self, _request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            self.status,
            headers={"content-encoding": self.encoding},
            stream=self,
        )


@asynccontextmanager
async def _gateway_service(
    stream: _GatewayResponseStream,
) -> AsyncGenerator[MailService, None]:
    with tempfile.TemporaryDirectory() as temporary:
        service = MailService(
            MailStore(Path(temporary) / "mail.db", {"one": b"x" * 32}, "one"),
            MailTransport(),
            "k" * 48,
            "http://scribe",
            {},
        )
        service.gateway = "http://gateway"
        client = httpx.AsyncClient(
            transport=httpx.MockTransport(stream.respond)
        )
        with patch(
            "galadril_plugins.utils.service.httpx.AsyncClient",
            return_value=client,
        ):
            yield service


class GatewayResponseLimits(unittest.IsolatedAsyncioTestCase):
    async def test_authorization_closes_over_budget_gateway_streams(
        self,
    ) -> None:
        cases = (
            (None, 1024, "Mail identity is no longer active"),
            ("a" * 32, 32768, "Deployed email configuration unavailable"),
        )
        for account, limit, error in cases:
            stream = _GatewayResponseStream((b" " * 1024,) * 64)
            actor = Principal(tenant="tenant", user="owner")
            with self.subTest(account=account):
                async with _gateway_service(stream) as service:
                    with self.assertRaisesRegex(MailError, f"^{error}$"):
                        if account is None:
                            await service.authorize(actor)
                        else:
                            _ = await service.pipeline_policies(actor, account)

                self.assertEqual(stream.bytes_read, limit + 1024)
                self.assertTrue(stream.closed)

    async def test_authorization_accepts_complete_body_at_limit(self) -> None:
        for account, limit in ((None, 1024), ("a" * 32, 32768)):
            body = b'{"active":true}'.ljust(limit)
            stream = _GatewayResponseStream((body[:512], body[512:]))
            actor = Principal(tenant="tenant", user="owner")
            with self.subTest(account=account):
                async with _gateway_service(stream) as service:
                    if account is None:
                        await service.authorize(actor)
                    else:
                        self.assertEqual(
                            await service.pipeline_policies(actor, account), ()
                        )

                self.assertEqual(stream.bytes_read, limit)
                self.assertTrue(stream.closed)

    async def test_authorization_rejects_status_and_content_encoding_before_read(
        self,
    ) -> None:
        for status, encoding in ((403, "identity"), (200, "gzip")):
            stream = _GatewayResponseStream(
                (b'{"active":true}',), status=status, encoding=encoding
            )
            actor = Principal(tenant="tenant", user="owner")
            with self.subTest(status=status, encoding=encoding):
                async with _gateway_service(stream) as service:
                    with self.assertRaisesRegex(
                        MailError, "^Mail identity is no longer active$"
                    ):
                        await service.authorize(actor)

                self.assertEqual(stream.bytes_read, 0)
                self.assertTrue(stream.closed)

    async def test_authorization_requires_a_boolean_identity_decision(
        self,
    ) -> None:
        stream = _GatewayResponseStream((b'{"active":1}',))
        actor = Principal(tenant="tenant", user="owner")
        async with _gateway_service(stream) as service:
            with self.assertRaisesRegex(
                MailError, "^Mail identity is no longer active$"
            ):
                await service.authorize(actor)

    async def test_malformed_gateway_response_returns_private_refusal(
        self,
    ) -> None:
        stream = _GatewayResponseStream((b'"not a policy object"',))
        actor = Principal(tenant="tenant", user="owner")
        async with _gateway_service(stream) as service:
            with self.assertRaisesRegex(
                MailError, "^Deployed email configuration unavailable$"
            ):
                _ = await service.pipeline_policies(actor, "a" * 32)

        self.assertTrue(stream.closed)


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
