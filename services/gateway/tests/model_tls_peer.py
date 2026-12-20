"""A short-lived private Mistral peer for the Rust broker integration test."""

import base64
import json
import os
import signal
import socket
import ssl
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from pydantic import JsonValue, TypeAdapter

_HOST = "mistral.example.org"
_OBJECT = TypeAdapter(dict[str, JsonValue])
_CLIENT_FILES = {
    "trusted-client": "trusted-client.pem",
    "foreign-client": "foreign-client.pem",
    "unknown-ca-client": "unknown-ca-client.pem",
}


def _client(
    builder: x509.CertificateBuilder,
    issuer: ec.EllipticCurvePrivateKey,
    name: str,
) -> bytes:
    """Issue a synthetic client identity and hand its key to the Rust fixture privately."""
    key = ec.generate_private_key(ec.SECP256R1())
    certificate = (
        builder.subject_name(
            x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        )
        .serial_number(x509.random_serial_number())
        .public_key(key.public_key())
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]),
            critical=False,
        )
        .sign(issuer, hashes.SHA256())
    )
    path = Path(gettempdir()) / _CLIENT_FILES[name]
    with os.fdopen(
        os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
    ) as stream:
        stream.write(certificate.public_bytes(serialization.Encoding.PEM))
        stream.write(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
    return certificate.public_bytes(serialization.Encoding.DER)


def _identity(directory: Path) -> tuple[ssl.SSLContext, str]:
    """Issue a one-use certificate scoped only to the fixture DNS name."""
    now = datetime.now(UTC)
    issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Broker test")])
    ca = ec.generate_private_key(ec.SECP256R1())
    key = ec.generate_private_key(ec.SECP256R1())
    builder = (
        x509.CertificateBuilder()
        .issuer_name(issuer)
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(minutes=5))
    )
    root = (
        builder.subject_name(issuer)
        .serial_number(x509.random_serial_number())
        .public_key(ca.public_key())
        .add_extension(
            x509.BasicConstraints(ca=True, path_length=0), critical=True
        )
        .sign(ca, hashes.SHA256())
    )
    leaf = (
        builder.subject_name(
            x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, _HOST)])
        )
        .serial_number(x509.random_serial_number())
        .public_key(key.public_key())
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(_HOST)]), critical=False
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .sign(ca, hashes.SHA256())
    )
    cert_path = directory / "cert.pem"
    key_path = directory / "key.pem"
    cert_path.write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert_path, key_path)
    authority = root.public_bytes(serialization.Encoding.PEM).decode("ascii")
    context.load_verify_locations(cadata=authority)
    context.verify_mode = ssl.CERT_OPTIONAL
    _Peer.allowed_client = _client(builder, ca, "trusted-client")
    _client(builder, ca, "foreign-client")
    _client(
        builder, ec.generate_private_key(ec.SECP256R1()), "unknown-ca-client"
    )
    return context, authority


class _Peer(BaseHTTPRequestHandler):
    """Check the wire protocol and reject unauthenticated calls."""

    allowed_client: bytes
    connection: socket.socket

    def _authorized(self) -> bool:
        if not isinstance(self.connection, ssl.SSLSocket):
            return False
        cert = self.connection.getpeercert(binary_form=True)
        authorization = self.headers.get_all("Authorization", [])
        keys = self.headers.get_all("x-api-key", [])
        prefix = self.path.removeprefix("/").partition("/")[0]
        if prefix == "mutual":
            return (
                cert == self.allowed_client and not authorization and not keys
            )
        if cert:
            return False
        if prefix == "apikey":
            return keys == ["recorded"] and not authorization
        if prefix == "basic":
            expected = "Basic " + base64.b64encode(b"user:pass").decode("ascii")
            return authorization == [expected] and not keys
        return (
            prefix in {"v1", "redirect"}
            and authorization == ["Bearer recorded"]
            and not keys
        )

    def log_message(self, format: str, *args: object) -> None:
        """Suppress request logging."""

    def _reply(self, payload: dict[str, JsonValue]) -> None:
        encoded = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self) -> None:
        if not self._authorized():
            self.send_error(401)
        elif self.path == "/redirect/models":
            self.send_response(307)
            self.send_header("Location", "/v1/models")
            self.end_headers()
        elif self.path.endswith("/models"):
            self._reply(
                {
                    "data": [
                        {
                            "id": "small",
                            "capabilities": {"completion_chat": True},
                        }
                    ]
                }
            )
        else:
            self.send_error(404)

    def do_POST(self) -> None:
        if not self._authorized():
            self.send_error(401)
            return
        length = int(self.headers.get("Content-Length", "0"))
        if (
            not self.path.endswith("/chat/completions")
            or not 1 <= length <= 2048
        ):
            self.send_error(400)
            return
        payload = _OBJECT.validate_json(self.rfile.read(length))
        if payload != {
            "model": "small",
            "messages": [{"role": "user", "content": "question"}],
            "temperature": 0.0,
            "max_tokens": 15,
        }:
            self.send_error(400)
            return
        self._reply(
            {
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "answer"},
                    }
                ],
                "usage": {
                    "prompt_tokens": 6,
                    "completion_tokens": 1,
                    "total_tokens": 7,
                },
            }
        )


def main() -> None:
    """Bind the runner's private interface and publish public TLS metadata."""
    signal.alarm(45)
    with TemporaryDirectory() as directory:
        context, ca = _identity(Path(directory))
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
        # Route inspection uses no packets. Loopback is forbidden by the broker.
        route.connect(("192.0.2.1", 9))
        address, _ = TypeAdapter(tuple[str, int]).validate_python(
            route.getsockname(), strict=True
        )
    with HTTPServer((address, 0), _Peer) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        print(
            json.dumps(
                {"address": address, "port": server.server_port, "ca_pem": ca}
            ),
            flush=True,
        )
        server.serve_forever()


if __name__ == "__main__":
    main()
