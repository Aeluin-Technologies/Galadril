"""Private transport binds every use to the signed request and TLS peer."""

from __future__ import annotations

import hashlib
import hmac
import socket
import ssl
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from galadril_plugin_runtime.credentials import (
    CredentialClient,
    CredentialError,
    CredentialUse,
)
from pydantic import SecretStr, TypeAdapter

_ADDRESS = TypeAdapter(tuple[str, int])


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[ssl.SSLSocket]:
    """Exercise a real verified connection with ephemeral local test material."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name(
        [x509.NameAttribute(x509.NameOID.COMMON_NAME, "sensor.example")]
    )
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(minutes=10))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName("sensor.example")]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    pem = tmp_path / "server.pem"
    pem.write_bytes(
        cert.public_bytes(serialization.Encoding.PEM)
        + key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(pem)
    client = ssl.create_default_context(cafile=str(pem))
    with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as pool:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(5)
        with socket.create_connection(
            _ADDRESS.validate_python(listener.getsockname(), strict=True),
            timeout=5,
        ) as raw:
            peer = listener.accept()[0]
            peer.settimeout(5)
            future = pool.submit(server.wrap_socket, peer, server_side=True)
            with (
                client.wrap_socket(
                    raw, server_hostname="sensor.example"
                ) as verified,
                future.result(),
            ):
                yield verified


def test_only_the_fresh_request_can_open_the_workload_envelope(
    monkeypatch: pytest.MonkeyPatch,
    connection: ssl.SSLSocket,
) -> None:
    key = b"w" * 32
    saved: list[bytes] = []

    def authorize(request: httpx.Request) -> httpx.Response:
        assert (
            str(request.url)
            == "https://gateway/internal/extensions/v1/credential"
        )
        assert key not in request.content
        assert (
            request.headers["x-credential-proof"]
            == hmac.digest(
                key, b"galadril.use.v1\0" + request.content, hashlib.sha256
            ).hex()
        )
        if not saved:
            response_key = hmac.digest(
                key, b"galadril.reply.v1\0" + request.content, hashlib.sha256
            )
            nonce = b"x" * 12
            saved.append(
                nonce
                + AESGCM(response_key).encrypt(
                    nonce, b"example", request.content
                )
            )
        return httpx.Response(200, stream=httpx.ByteStream(saved[0]))

    transport = httpx.MockTransport(authorize)

    def select_transport(
        _client: httpx.Client, _url: httpx.URL
    ) -> httpx.MockTransport:
        return transport

    monkeypatch.setattr(httpx.Client, "_transport_for_url", select_transport)
    client = CredentialClient("https://gateway", SecretStr(key.decode()))
    host, port = (
        "sensor.example",
        _ADDRESS.validate_python(connection.getpeername(), strict=True)[1],
    )
    use = CredentialUse(
        tenant="tenant",
        user="owner",
        workspace_id=uuid4(),
        activation_revision=uuid4(),
        resource_id=uuid4(),
        resource_revision=1,
        slot="access",
        reference=uuid4(),
        revision=1,
        operation="collect",
        destination=f"{host}:{port}",
    )
    logins: list[SecretStr] = []
    login = logins.append
    for change in (
        {"destination": f"unapproved.example:{port}"},
        {"destination": f"{host}:{port - 1}"},
    ):
        with pytest.raises(CredentialError):
            client.authenticate(
                use.model_copy(update=change), connection, login
            )
    connection.context.check_hostname = False
    with pytest.raises(CredentialError):
        client.authenticate(use, connection, login)
    assert not saved
    connection.context.check_hostname = True
    client.authenticate(use, connection, login)
    with pytest.raises(CredentialError):
        client.authenticate(use, connection, login)
    assert logins == [SecretStr("example")]


def test_rejects_unverified_gateway_context_at_construction() -> None:
    context = ssl.create_default_context()
    context.check_hostname = False
    with pytest.raises(CredentialError):
        CredentialClient("https://gateway", SecretStr("w" * 32), tls=context)
