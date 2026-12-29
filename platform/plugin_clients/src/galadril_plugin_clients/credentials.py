"""One-use authentication for operator-trusted connector transports only.

The authenticated workload and its login adapter are part of the trust boundary.
Neither this client nor the callback is available to proposal workers or tools.
"""

from __future__ import annotations

import hmac
import ssl
import time
from collections.abc import Callable
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import UUID4, BaseModel, ConfigDict, Field, SecretStr


class CredentialError(RuntimeError):
    """No login may be attempted with the requested credential."""


class CredentialUse(BaseModel):
    """Exact scope, approved transport operation and live credential handle."""

    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, hide_input_in_errors=True
    )
    tenant: str = Field(min_length=1, max_length=64, repr=False)
    user: str = Field(min_length=1, max_length=256, repr=False)
    activation_revision: UUID
    workspace_id: UUID
    resource_id: UUID
    resource_revision: int = Field(ge=1, le=2**63 - 1)
    slot: str = Field(min_length=1, max_length=128)
    reference: UUID4
    revision: int = Field(ge=1, le=2**63 - 1)
    operation: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    destination: str = Field(min_length=1, max_length=259, repr=False)


class _Attempt(BaseModel):
    request_id: UUID4
    issued_at: int
    context: CredentialUse


def _check_peer(connection: object, expected: str) -> None:
    """Require the already-established TLS session to the pinned endpoint."""
    if (
        not isinstance(connection, ssl.SSLSocket)
        or not connection.context.check_hostname
        or connection.context.verify_mode != ssl.CERT_REQUIRED
        or connection.version() not in ("TLSv1.2", "TLSv1.3")
        or not connection.getpeercert()
        or not connection.server_hostname
        or f"{connection.server_hostname.lower()}:{connection.getpeername()[1]}"
        != expected
    ):
        raise CredentialError()


def _endpoint(origin: str) -> str:
    parsed = urlsplit(origin)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
        or parsed.port == 0
        or "\\" in origin
        or any(ord(char) < 33 or ord(char) > 126 for char in origin)
    ):
        raise CredentialError("Invalid credential service origin")
    return f"https://{parsed.netloc}/internal/extensions/v1/credential"


def _verified_context(context: ssl.SSLContext) -> ssl.SSLContext:
    """Check mutable transport policy at configuration and before each use."""
    if not context.check_hostname or context.verify_mode != ssl.CERT_REQUIRED:
        raise CredentialError("Gateway certificate verification is required")
    return context


class CredentialClient:
    """Private, synchronous client for an approved connector's login adapter."""

    def __init__(
        self,
        gateway_origin: str,
        key: SecretStr,
        *,
        tls: ssl.SSLContext | None = None,
    ) -> None:
        self._endpoint = _endpoint(gateway_origin)
        value = key.get_secret_value()
        if not 32 <= len(value) <= 4096 or any(
            ord(char) < 33 or ord(char) > 126 for char in value
        ):
            raise CredentialError("Invalid workload key")
        self._key = key
        self._tls = _verified_context(tls or ssl.create_default_context())

    def authenticate(
        self,
        use: CredentialUse,
        connection: ssl.SSLSocket,
        login: Callable[[SecretStr], None],
    ) -> None:
        """Authenticate this verified connection once, outside the event loop.

        Supply only the trusted transport's fixed login implementation. The
        transport owns network admission, approval and protocol errors.
        """
        try:
            _check_peer(connection, use.destination)
            attempt = _Attempt(
                context=use, request_id=uuid4(), issued_at=int(time.time())
            )
            body = attempt.model_dump_json().encode()
            key = self._key.get_secret_value().encode()
            proof = hmac.digest(key, b"galadril.use.v1\0" + body, "sha256")
            envelope = self._send(body, proof.hex())
            response_key = hmac.digest(
                key, b"galadril.reply.v1\0" + body, "sha256"
            )
            _check_peer(connection, use.destination)
            if not 0 <= time.time() - attempt.issued_at <= 30:
                raise CredentialError()
            value = AESGCM(response_key).decrypt(
                envelope[:12], envelope[12:], body
            )
            credential = SecretStr(value.decode())
            del value
        except Exception:
            pass
        else:
            login(credential)
            return
        raise CredentialError("Credential unavailable")

    def _send(self, body: bytes, proof: str) -> bytes:
        deadline = time.monotonic() + 10
        with (
            httpx.Client(
                timeout=5,
                transport=httpx.HTTPTransport(
                    verify=_verified_context(self._tls), trust_env=False
                ),
                trust_env=False,
                follow_redirects=False,
            ) as client,
            client.stream(
                "POST",
                self._endpoint,
                content=body,
                headers={
                    "content-type": "application/json",
                    "x-credential-proof": proof,
                    "accept-encoding": "identity",
                    "cache-control": "no-store",
                },
            ) as response,
        ):
            if (
                response.status_code != 200
                or response.headers.get("content-encoding", "identity")
                != "identity"
            ):
                raise CredentialError()
            envelope = bytearray()
            for chunk in response.iter_raw():
                if (
                    len(envelope) + len(chunk) > 16384 + 28
                    or time.monotonic() > deadline
                ):
                    raise CredentialError()
                envelope.extend(chunk)
            return bytes(envelope)
