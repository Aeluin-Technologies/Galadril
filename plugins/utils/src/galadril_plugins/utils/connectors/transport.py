"""TLS-only mail adapters pin resolved addresses before authenticating."""

from __future__ import annotations

import imaplib
import ipaddress
import smtplib
import socket
import ssl
from collections.abc import Callable, Sequence

from galadril_plugins.utils.connectors.login import VaultLogin
from galadril_plugins.utils.connectors.mime import (
    MAX_MESSAGE_BYTES,
    parse_message,
)
from galadril_plugins.utils.errors import MailError
from galadril_plugins.utils.models import (
    ConnectionInput,
    Credentials,
    MailMessage,
)


class SmtpAuthenticationError(MailError):
    """Identifies a rejection before SMTP can accept any message data."""


def validate_addresses(
    addresses: tuple[str, ...], allowed_networks: tuple[str, ...]
) -> None:
    networks = tuple(ipaddress.ip_network(value) for value in allowed_networks)
    if not addresses or len(addresses) > 32:
        raise MailError("Mail server address unavailable")
    for value in addresses:
        address = ipaddress.ip_address(value)
        if not address.is_global and not any(
            address in network for network in networks
        ):
            raise MailError("Mail server network is not allowed")


def resolve_host(
    host: str, port: int, allowed_networks: tuple[str, ...]
) -> str:
    answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses = tuple(dict.fromkeys(str(answer[4][0]) for answer in answers))
    validate_addresses(addresses, allowed_networks)
    return addresses[0]


class SafeIMAP(imaplib.IMAP4_SSL):
    def __init__(
        self, host: str, port: int, pinned: str, *, timeout: float = 15
    ) -> None:
        self.pinned = pinned
        self._tls_context = ssl.create_default_context()
        super().__init__(
            host, port, ssl_context=self._tls_context, timeout=timeout
        )

    def _create_socket(self, timeout: float | None) -> ssl.SSLSocket:
        stream = socket.create_connection((self.pinned, self.port), timeout)
        try:
            return self._tls_context.wrap_socket(
                stream, server_hostname=self.host
            )
        except BaseException:
            stream.close()
            raise

    def read(self, size: int) -> bytes:
        if size > MAX_MESSAGE_BYTES:
            raise MailError("IMAP literal exceeds size limit")
        return super().read(size)


class SafeSMTP(smtplib.SMTP):
    def __init__(
        self, host: str, port: int, pinned: str, *, timeout: float = 15
    ) -> None:
        self.pinned, self.implicit_tls = pinned, port in (443, 465, 8465)
        self.context = ssl.create_default_context()
        super().__init__(host, port, timeout=timeout)
        try:
            if not self.implicit_tls:
                self.starttls(context=self.context)
            self.ehlo()
        except BaseException:
            self.close()
            raise

    def _get_socket(
        self, host: str, port: int, timeout: float | None
    ) -> socket.socket:
        stream = socket.create_connection((self.pinned, port), timeout)
        if not self.implicit_tls:
            return stream
        try:
            return self.context.wrap_socket(stream, server_hostname=host)
        except BaseException:
            stream.close()
            raise


def _login(client: SafeIMAP, credentials: Credentials | VaultLogin) -> None:
    """Translate authentication errors without retaining provider responses."""
    if isinstance(credentials, VaultLogin):
        credentials.authenticate(
            "synchronize", client.sock, lambda secret: _login(client, secret)
        )
        return
    try:
        if credentials.auth == "password":
            client.login(
                credentials.username, credentials.password.get_secret_value()
            )
        else:
            response = f"user={credentials.username}\x01auth=Bearer {credentials.password.get_secret_value()}\x01\x01".encode()
            client.authenticate(
                "XOAUTH2", lambda challenge: response if not challenge else b""
            )
    except imaplib.IMAP4.abort:
        raise MailError("CONNECTION_UNAVAILABLE") from None
    except imaplib.IMAP4.error:
        raise MailError("AUTHENTICATION_FAILED") from None


def _smtp_login(
    client: SafeSMTP, credentials: Credentials | VaultLogin
) -> None:
    """Keep authentication errors independent of sensitive provider responses."""
    if isinstance(credentials, VaultLogin):
        credentials.authenticate(
            "submit", client.sock, lambda secret: _smtp_login(client, secret)
        )
        return
    try:
        if credentials.auth == "password":
            client.login(
                credentials.username, credentials.password.get_secret_value()
            )
        else:
            token = f"user={credentials.username}\x01auth=Bearer {credentials.password.get_secret_value()}\x01\x01"

            def answer(challenge: bytes | None = None) -> str:
                return token if challenge is None else ""

            client.auth("XOAUTH2", answer)
    except smtplib.SMTPAuthenticationError:
        raise SmtpAuthenticationError("AUTHENTICATION_FAILED") from None
    except smtplib.SMTPException:
        raise MailError("CONNECTION_UNAVAILABLE") from None


def _response_bytes(values: Sequence[object], failure: str) -> bytes:
    """Require the first IMAP response payload without exposing its contents."""
    if values and isinstance(payload := values[0], bytes):
        return payload
    raise MailError(failure)


def _uid_state(values: Sequence[object]) -> int:
    """Read UIDVALIDITY or UIDNEXT before using it as a durable cursor."""
    failure = "IMAP server did not provide durable UID identity"
    try:
        return int(_response_bytes(values, failure))
    except ValueError:
        raise MailError(failure) from None


def _message_literal(parts: Sequence[object]) -> bytes:
    """Require one FETCH literal and leave the response trailer unread by MIME."""
    raw: bytes | None = None
    for part in parts:
        match part:
            case tuple((object(), bytes() as literal)):
                if raw is not None:
                    raise MailError("Ambiguous IMAP message")
                raw = literal
            case _:
                continue

    if raw is None:
        raise MailError("IMAP message unavailable")
    return raw


class MailTransport:
    __slots__ = ("_networks",)

    def __init__(self, allowed_networks: tuple[str, ...] = ()) -> None:
        self._networks = allowed_networks

    @property
    def allowed_networks(self) -> tuple[str, ...]:
        return self._networks

    def validate_servers(
        self, imap_host: str, smtp_host: str, smtp_port: int
    ) -> None:
        """Verify pinned TLS handshakes without sending credentials or mail."""
        if imap_host:
            self.validate_receiving(imap_host)
        with SafeSMTP(
            smtp_host,
            smtp_port,
            resolve_host(smtp_host, smtp_port, self._networks),
            timeout=5,
        ):
            pass

    def test(
        self, config: ConnectionInput, credentials: Credentials | VaultLogin
    ) -> None:
        with SafeSMTP(
            config.smtp_host,
            config.smtp_port,
            resolve_host(config.smtp_host, config.smtp_port, self._networks),
        ) as client:
            _smtp_login(client, credentials)
            if client.noop()[0] != 250:
                raise MailError("Mail connection rejected")
        if config.imap_host:
            self.test_receiving(config, credentials)

    def validate_receiving(self, imap_host: str) -> None:
        """Check only the pinned TLS endpoint for incoming mail."""
        if not imap_host:
            raise MailError("Receiving is not configured for this connection")
        with SafeIMAP(
            imap_host,
            993,
            resolve_host(imap_host, 993, self._networks),
            timeout=5,
        ):
            pass

    def test_receiving(
        self, config: ConnectionInput, credentials: Credentials | VaultLogin
    ) -> None:
        """Verify inbound authentication without changing the mailbox."""
        if not config.imap_host:
            raise MailError("Receiving is not configured for this connection")
        with SafeIMAP(
            config.imap_host,
            config.imap_port,
            resolve_host(config.imap_host, config.imap_port, self._networks),
        ) as client:
            _login(client, credentials)
            if client.noop()[0] != "OK":
                raise MailError("Mail connection rejected")

    def sync(
        self,
        config: ConnectionInput,
        credentials: Credentials | VaultLogin,
        cursor: Callable[[str], tuple[int | None, int]],
        consume: Callable[[str, int, int, MailMessage], None],
        advance: Callable[[str, int, int], None],
        *,
        history_boundary: Callable[[str, int, int], int] | None = None,
    ) -> int:
        if not config.imap_host:
            return 0
        processed = 0
        with SafeIMAP(
            config.imap_host,
            config.imap_port,
            resolve_host(config.imap_host, config.imap_port, self._networks),
        ) as client:
            _login(client, credentials)
            for folder in config.folders:
                status, _ = client.select('"' + folder + '"', readonly=True)
                if status != "OK":
                    raise MailError("Selected mail folder unavailable")
                validity_values = client.response("UIDVALIDITY")[1]
                next_values = client.response("UIDNEXT")[1]
                validity = _uid_state(validity_values)
                next_uid = _uid_state(next_values)

                old_validity, old_uid = cursor(folder)
                cutoff = (
                    history_boundary(folder, validity, next_uid)
                    if history_boundary is not None
                    else 0
                )
                if old_validity is None and config.initial_sync == "new":
                    advance(folder, validity, max(0, next_uid - 1))
                    continue
                start = old_uid + 1 if old_validity == validity else 1
                end = min(start + 4095, next_uid - 1)
                if start > end:
                    continue

                status, results = client.uid("search", "UID", f"{start}:{end}")
                if status != "OK":
                    raise MailError("IMAP search failed")
                uids = _response_bytes(results, "IMAP search failed").split()
                if len(uids) > 4096:
                    raise MailError("IMAP response exceeds batch limit")
                try:
                    numbers = sorted({int(uid) for uid in uids})
                except ValueError:
                    raise MailError("IMAP search failed") from None
                if len(numbers) != len(uids) or any(
                    not start <= number <= end for number in numbers
                ):
                    raise MailError("IMAP UID escaped requested range")
                batch = numbers[:25]
                for number in batch:
                    status, parts = client.uid(
                        "fetch", str(number), "(RFC822.SIZE BODY.PEEK[])"
                    )
                    if status != "OK":
                        raise MailError("IMAP message fetch failed")
                    message = parse_message(_message_literal(parts))
                    consume(
                        folder,
                        validity,
                        number,
                        message.model_copy(
                            update={"historical": number <= cutoff}
                        ),
                    )
                    processed += 1
                advance(
                    folder, validity, batch[-1] if len(numbers) > 25 else end
                )
        return processed

    def send(
        self,
        config: ConnectionInput,
        credentials: Credentials | VaultLogin,
        recipients: tuple[str, ...],
        raw: bytes,
    ) -> None:
        with SafeSMTP(
            config.smtp_host,
            config.smtp_port,
            resolve_host(config.smtp_host, config.smtp_port, self._networks),
        ) as client:
            _smtp_login(client, credentials)
            refused = client.sendmail(config.address, recipients, raw)
            if refused:
                raise MailError(
                    "Some recipients were rejected; reconcile delivery"
                )
