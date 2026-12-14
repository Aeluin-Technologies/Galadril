"""Run disposable accounts through the same local TLS server and Utils collector as CI."""

import asyncio
import imaplib
import secrets
import socket
import ssl
import threading
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from galadril_plugins.utils.connectors.transport import MailTransport
from galadril_plugins.utils.models import (
    ConnectionInput,
    Credentials,
    MailMessage,
    Principal,
)
from galadril_plugins.utils.store import MailError, MailStore
from galadril_plugins.utils.sync.collection import collect
from pydantic import SecretStr

from plugins.tests.mail_fixture import IMAPServer, LocalAccount, certificates


@dataclass(frozen=True)
class Inbox:
    """An authenticated account in the ephemeral shared, encrypted test store."""

    store: MailStore
    owner: Principal
    identifier: str

    def messages(self, query: str = "") -> list[tuple[str, MailMessage]]:
        """Follow pagination even if an intermediate page has no matches."""
        results: list[tuple[str, MailMessage]] = []
        cursor = 0
        while True:
            page = self.store.message_page(
                self.owner, self.identifier, before=cursor, query=query
            )
            items = page["items"]
            if not isinstance(items, list):
                raise ValueError("Invalid message page")
            for item in items:
                if not isinstance(item, dict):
                    raise ValueError("Missing message summary")
                key = item.get("id")
                if not isinstance(key, str):
                    raise ValueError("Missing message identity")
                results.append(
                    (key, self.store.message(self.owner, self.identifier, key))
                )
            previous = cursor
            cursor = page["next_before"]
            if (
                type(cursor) is not int
                or cursor < 0
                or (previous and cursor >= previous)
            ):
                raise ValueError("Invalid message cursor")
            if not cursor:
                return results


@dataclass(frozen=True)
class Collection:
    """Expose the primary account and aggregate controls only to the benchmark driver."""

    primary: Inbox
    other_id: str
    counts: tuple[int, int]
    replayed: tuple[int, int]
    refusals: int


@contextmanager
def _loopback(
    directory: Path, accounts: tuple[tuple[LocalAccount, SecretStr], ...]
) -> Generator[None]:
    context, ca = certificates(directory)
    with IMAPServer(context, accounts) as server:
        endpoint = server.endpoint()
        connect = socket.create_connection
        trusted = ssl.create_default_context(cafile=ca)

        def route(
            address: tuple[str, int], timeout: float | None = None
        ) -> socket.socket:
            if address not in (
                ("::1", 993),
                ("127.0.0.1", 993),
                ("localhost", 993),
            ):
                raise ValueError("Only loopback IMAP is available in this test")
            return connect(endpoint, timeout)

        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with (
                patch("socket.create_connection", new=route),
                patch("ssl.create_default_context", return_value=trusted),
            ):
                yield
        finally:
            server.shutdown()
            thread.join(timeout=5)


@dataclass(frozen=True)
class _Connection:
    inbox: Inbox
    config: ConnectionInput
    login: Credentials

    @classmethod
    def create(
        cls,
        store: MailStore,
        account: LocalAccount,
        password: SecretStr,
        owner: Principal,
    ) -> "_Connection":
        config = ConnectionInput(
            name="Synthetic IMAP",
            address=account.address,
            imap_host="localhost",
            folders=tuple(account.folders),
            initial_sync="all",
        )
        login = Credentials(username=account.address, password=password)
        identifier = store.create(owner, config, login)["id"]
        if not isinstance(identifier, str):
            raise ValueError("Invalid connection receipt")
        return cls(Inbox(store, owner, identifier), config, login)

    async def sync(self) -> int:
        return await collect(
            self.inbox.store,
            MailTransport(("127.0.0.1/32", "::1/128")),
            self.inbox.owner,
            self.inbox.identifier,
            self.config,
            self.login,
        )

    async def drain(self, expected: int) -> tuple[int, int]:
        total = 0
        for _ in range(expected // 25 + 2):
            received = await self.sync()
            total += received
            if received == 0:
                break
        if total != expected or len(self.inbox.messages()) != expected:
            raise AssertionError("Incomplete IMAP batch")
        replay = await self.sync()
        if replay:
            raise AssertionError("Replayed messages after a full sync")
        return total, replay

    def require_isolation(self, other: "_Connection") -> int:
        try:
            self.inbox.store.messages(self.inbox.owner, other.inbox.identifier)
        except MailError:
            pass
        else:
            raise AssertionError("Foreign account accessible")
        with imaplib.IMAP4_SSL(
            "localhost",
            993,
            ssl_context=ssl.create_default_context(),
            timeout=10,
        ) as client:
            try:
                client.login(
                    other.login.username, self.login.password.get_secret_value()
                )
            except imaplib.IMAP4.error:
                return 2
        raise AssertionError("Foreign mailbox accessible")


async def _collect_accounts(
    directory: Path,
    primary: LocalAccount,
    negative: LocalAccount,
    *,
    owners: tuple[Principal, Principal] | None = None,
) -> Collection:
    """Collect both accounts locally without routing any mailbox over a public network."""
    store = MailStore(
        directory / "mail.db", {"v1": secrets.token_bytes(32)}, "v1"
    )
    accounts = tuple(
        (account, SecretStr(secrets.token_urlsafe(32)))
        for account in (primary, negative)
    )

    def ephemeral() -> Principal:
        return Principal(tenant=str(uuid4()), user=str(uuid4()))

    owners = owners or (ephemeral(), ephemeral())
    if owners[0].tenant == owners[1].tenant:
        raise ValueError("Independent tenants required")
    first, second = (
        _Connection.create(store, *entry, owner)
        for entry, owner in zip(accounts, owners, strict=True)
    )
    with _loopback(directory, accounts):
        blocked = await asyncio.to_thread(first.require_isolation, second)
        blocked += await asyncio.to_thread(second.require_isolation, first)
        count_a, replay_a = await first.drain(
            sum(map(len, primary.folders.values()))
        )
        count_b, replay_b = await second.drain(
            sum(map(len, negative.folders.values()))
        )
    return Collection(
        first.inbox,
        second.inbox.identifier,
        (count_a, count_b),
        (replay_a, replay_b),
        blocked,
    )


async def collect_accounts(
    directory: Path,
    primary: LocalAccount,
    negative: LocalAccount,
    *,
    owners: tuple[Principal, Principal] | None = None,
) -> Collection:
    """Offload the TLS fixture and synchronous store lifecycle from the scenario loop."""

    def run() -> Collection:
        return asyncio.run(
            _collect_accounts(directory, primary, negative, owners=owners)
        )

    return await asyncio.to_thread(run)
