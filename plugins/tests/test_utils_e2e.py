"""Real TLS IMAP and SMTP exercise collection, approval and one-shot delivery."""

from __future__ import annotations

import asyncio
import socket
import socketserver
import ssl
import tempfile
import threading
import unittest
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import override
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
from galadril_plugin_runtime.credentials import CredentialClient, CredentialUse
from galadril_plugin_sdk.instances import VaultReference
from galadril_plugins.utils.accounts.mailbox import Mailbox
from galadril_plugins.utils.connectors.login import VaultLogin
from galadril_plugins.utils.connectors.transport import MailTransport
from galadril_plugins.utils.models import (
    ConnectionInput,
    Credentials,
    Principal,
    ResponseProfile,
)
from galadril_plugins.utils.service import MailService, Operation
from galadril_plugins.utils.store import MailError, MailStore
from pydantic import SecretStr

from plugins.tests.json_assertions import json_at
from plugins.tests.mail_fixture import (
    IMAPServer,
    LocalAccount,
    TLSMailServer,
    certificates,
)

RAW = b"From: alice@example.org\r\nTo: me@example.org\r\nDate: Fri, 23 Oct 2026 12:00:00 +0000\r\nMessage-ID: <question@example.org>\r\nSubject: Delivery date\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nWhen will this ship?\r\n"
DELIVERIES: list[bytes] = []


class FixtureCredentials(CredentialClient):
    """Record the request on real TLS sockets without invoking a live vault."""

    def __init__(self) -> None:
        super().__init__("https://gateway.invalid", SecretStr("k" * 32))
        self.uses: list[CredentialUse] = []

    @override
    def authenticate(
        self,
        use: CredentialUse,
        connection: ssl.SSLSocket,
        login: Callable[[SecretStr], None],
    ) -> None:
        if (
            not connection.getpeercert()
            or connection.server_hostname != "localhost"
        ):
            raise AssertionError(
                "Login attempted without an authenticated peer"
            )
        self.uses.append(use)
        login(SecretStr('{"username":"fixture","password":"fixture-password"}'))


class FixtureMailService(MailService):
    """Use the test inference transport while exercising real TLS mail sockets."""

    client: httpx.AsyncClient

    @override
    @asynccontextmanager
    async def http(self) -> AsyncGenerator[httpx.AsyncClient, None]:
        yield self.client


class SMTPHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        self.wfile.write(b"220 localhost ESMTP\r\n")
        while line := self.rfile.readline(8192):
            command = line.split(maxsplit=1)[0].upper()
            if command == b"EHLO":
                self.wfile.write(
                    b"250-localhost\r\n250-AUTH PLAIN LOGIN\r\n250 SIZE 12582912\r\n"
                )
            elif command == b"AUTH":
                self.wfile.write(b"235 authenticated\r\n")
            elif command in {b"MAIL", b"RCPT", b"RSET", b"NOOP"}:
                self.wfile.write(b"250 accepted\r\n")
            elif command == b"DATA":
                self.wfile.write(b"354 send data\r\n")
                body = bytearray()
                while part := self.rfile.readline(65536):
                    if part == b".\r\n":
                        break
                    body.extend(part)
                DELIVERIES.append(bytes(body))
                self.wfile.write(b"250 queued\r\n")
            elif command == b"QUIT":
                self.wfile.write(b"221 bye\r\n")
                return
            else:
                self.wfile.write(b"500 unknown\r\n")


class MailEndToEnd(unittest.TestCase):
    def test_real_collection_draft_human_approval_and_single_smtp_delivery(
        self,
    ) -> None:
        DELIVERIES.clear()
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            context, ca = certificates(directory)
            imap = IMAPServer(
                context,
                (
                    (
                        LocalAccount("fixture", {"INBOX": (RAW,)}),
                        SecretStr("fixture-password"),
                    ),
                    (
                        LocalAccount("me@example.org", {"INBOX": (RAW,)}),
                        SecretStr("test-password"),
                    ),
                ),
            )
            smtp = TLSMailServer(SMTPHandler, context)
            threads = [
                threading.Thread(target=server.serve_forever, daemon=True)
                for server in (imap, smtp)
            ]
            for thread in threads:
                thread.start()
            original_connect = socket.create_connection
            original_context = ssl.create_default_context

            def connect(
                address: tuple[str, int],
                timeout: float | None = None,
                source_address: tuple[str, int] | None = None,
            ) -> socket.socket:
                host, port = address
                mapped = (
                    imap.endpoint()
                    if port == 993
                    else smtp.endpoint()
                    if port == 465
                    else (host, port)
                )
                return original_connect(mapped, timeout, source_address)

            async def run() -> None:
                actor = Principal(tenant="tenant", user="owner")
                store = MailStore(
                    directory / "mail.db", {"v1": b"k" * 32}, "v1"
                )
                config = ConnectionInput(
                    name="Test",
                    address="me@example.org",
                    imap_host="localhost",
                    smtp_host="localhost",
                    initial_sync="all",
                )
                identifier = store.create(
                    actor,
                    config,
                    Credentials(
                        username="me@example.org",
                        password=SecretStr("test-password"),
                    ),
                )["id"]
                assert isinstance(identifier, str)
                credentials = FixtureCredentials()
                mailbox = Mailbox(
                    UUID(identifier),
                    config,
                    VaultReference(reference=str(uuid4()), revision=4),
                )
                login = VaultLogin(
                    credentials, actor, uuid4(), uuid4(), mailbox, 7
                )
                await asyncio.to_thread(
                    MailTransport(("127.0.0.0/8", "::1/128")).test,
                    config,
                    login,
                )
                self.assertEqual(
                    [
                        (
                            item.operation,
                            item.destination,
                            item.revision,
                            item.resource_revision,
                        )
                        for item in credentials.uses
                    ],
                    [
                        ("submit", "localhost:465", 4, 7),
                        ("synchronize", "localhost:993", 4, 7),
                    ],
                )
                self.assertEqual(DELIVERIES, [])
                store.save_profile(
                    actor,
                    identifier,
                    ResponseProfile(
                        model="local", skill_ids=(), mode="approval"
                    ),
                )
                service = FixtureMailService(
                    store,
                    MailTransport(("127.0.0.0/8", "::1/128")),
                    "x" * 48,
                    "http://scribe",
                    {},
                )
                service.gateway = "http://gateway"

                def inference(request: httpx.Request) -> httpx.Response:
                    if request.url.path == "/internal/extensions/v1/authorize":
                        return httpx.Response(200, json={"active": True})
                    return httpx.Response(
                        200,
                        json={
                            "body": "We are checking your delivery date.",
                            "summary": "Asks for the delivery date",
                            "category": "support",
                            "model": "local",
                        },
                    )

                async with httpx.AsyncClient(
                    transport=httpx.MockTransport(inference)
                ) as client:
                    service.client = client
                    await service.operate(
                        actor, Operation(operation="sync", account=identifier)
                    )
                    self.assertEqual(len(store.messages(actor, identifier)), 1)
                    self.assertEqual(store.drafts(actor, identifier), [])
                    self.assertTrue(
                        json_at(
                            store.messages(actor, identifier)[0]["message"],
                            "historical",
                        )
                    )
                    await service.operate(
                        actor,
                        Operation(
                            operation="generate",
                            account=identifier,
                            message=json_at(
                                store.messages(actor, identifier)[0],
                                "id",
                                expected=str,
                            ),
                        ),
                    )
                    drafts = store.drafts(actor, identifier)
                    self.assertEqual(len(drafts), 1)
                    draft_id = drafts[0]["id"]
                    assert isinstance(draft_id, str)
                    with self.assertRaises(MailError):
                        await service.operate(
                            actor,
                            Operation(
                                operation="send",
                                account=identifier,
                                draft=draft_id,
                                revision=1,
                            ),
                        )
                    await service.operate(
                        actor,
                        Operation(
                            operation="approve",
                            account=identifier,
                            draft=draft_id,
                            revision=1,
                        ),
                    )
                    await service.operate(
                        actor,
                        Operation(
                            operation="send",
                            account=identifier,
                            draft=draft_id,
                            revision=1,
                        ),
                    )
                    self.assertEqual(len(DELIVERIES), 1)
                    self.assertIn(
                        b"In-Reply-To: <question@example.org>", DELIVERIES[0]
                    )
                    self.assertEqual(
                        store.drafts(actor, identifier)[0]["status"], "sent"
                    )
                    with self.assertRaises(MailError):
                        await service.operate(
                            actor,
                            Operation(
                                operation="send",
                                account=identifier,
                                draft=draft_id,
                                revision=1,
                            ),
                        )
                    await service.operate(
                        actor, Operation(operation="sync", account=identifier)
                    )
                    self.assertEqual(len(store.messages(actor, identifier)), 1)
                    self.assertEqual(len(DELIVERIES), 1)

            try:
                with (
                    patch("socket.create_connection", side_effect=connect),
                    patch(
                        "galadril_plugins.utils.connectors.transport.ssl.create_default_context",
                        side_effect=lambda: original_context(cafile=ca),
                    ),
                ):
                    asyncio.run(run())
            finally:
                for server in (imap, smtp):
                    server.shutdown()
                    server.server_close()
                for thread in threads:
                    thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
