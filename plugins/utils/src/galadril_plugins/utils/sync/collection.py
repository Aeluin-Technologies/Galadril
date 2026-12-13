"""Collect one bounded IMAP batch, retaining per-folder progress."""

import asyncio
from threading import Event

from galadril_plugins.utils.connectors.login import VaultLogin
from galadril_plugins.utils.connectors.transport import MailTransport
from galadril_plugins.utils.models import (
    ConnectionInput,
    Credentials,
    MailMessage,
    Principal,
)
from galadril_plugins.utils.store import MailError, MailStore


async def collect(
    store: MailStore,
    transport: MailTransport,
    actor: Principal,
    identifier: str,
    config: ConnectionInput,
    login: Credentials | VaultLogin,
) -> int:
    """Persist each occurrence and its cursor in one transaction.

    Raises:
        MailError: A disabled, inaccessible or incomplete account cannot sync.
    """
    if not config.enabled:
        raise MailError("Connection is disabled")
    if not config.imap_host:
        raise MailError("Receiving is not configured for this connection")

    stopping = Event()

    def check_running() -> None:
        if stopping.is_set():
            raise MailError("IMAP collection cancelled")

    def cursor(folder: str) -> tuple[int | None, int]:
        check_running()
        return store.cursor(actor, identifier, folder)

    def consume(
        folder: str, validity: int, uid: int, message: MailMessage
    ) -> None:
        check_running()
        store.record_message(actor, identifier, folder, validity, uid, message)

    def advance(folder: str, validity: int, uid: int) -> None:
        check_running()
        store.advance(actor, identifier, folder, validity, uid)

    def boundary(folder: str, validity: int, next_uid: int) -> int:
        check_running()
        return store.history_boundary(
            actor, identifier, folder, validity, next_uid
        )

    worker = asyncio.create_task(
        asyncio.to_thread(
            transport.sync,
            config,
            login,
            cursor,
            consume,
            advance,
            history_boundary=boundary,
        )
    )
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        # Keep the caller's mailbox lock until the blocking connection closes.
        stopping.set()
        await asyncio.gather(worker, return_exceptions=True)
        raise
