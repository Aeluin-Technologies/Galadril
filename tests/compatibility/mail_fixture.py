"""Shared TLS fixture and read-only, account-scoped IMAP protocol for local tests."""

import hmac
import re
import socketserver
import ssl
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from pydantic import SecretStr, TypeAdapter

_IPV4_ADDRESS = TypeAdapter(tuple[str, int])


class TLSMailServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        handler: type[socketserver.BaseRequestHandler],
        context: ssl.SSLContext,
    ) -> None:
        self.context = context
        super().__init__(("127.0.0.1", 0), handler)

    def get_request(self) -> tuple[ssl.SSLSocket, tuple[str, int]]:
        request = super().get_request()
        stream = request[0]
        address = _IPV4_ADDRESS.validate_python(
            cast(object, request[1]), strict=True
        )
        stream.settimeout(10)
        return self.context.wrap_socket(stream, server_side=True), address

    def endpoint(self) -> tuple[str, int]:
        """Return the localhost IPv4 endpoint selected by the kernel."""
        return _IPV4_ADDRESS.validate_python(self.server_address, strict=True)


@dataclass(frozen=True)
class LocalAccount:
    """Raw RFC 5322 sources in IMAP UID order, isolated by the logged-in user."""

    address: str
    folders: dict[str, tuple[bytes, ...]] = field(repr=False)


class IMAPServer(TLSMailServer):
    """Serve a frozen synthetic mailbox per TLS login, with no SMTP or external route."""

    def __init__(
        self,
        context: ssl.SSLContext,
        accounts: tuple[tuple[LocalAccount, SecretStr], ...],
    ) -> None:
        self.accounts = {
            account.address: (account, password)
            for account, password in accounts
        }
        if len(self.accounts) != len(accounts):
            raise ValueError("Duplicate fixture login")
        super().__init__(IMAPHandler, context)


class IMAPHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        if not isinstance(self.server, IMAPServer):
            raise TypeError("IMAP requires an account store")
        self.wfile.write(b"* OK ready\r\n")
        account: LocalAccount | None = None
        folder: tuple[bytes, ...] | None = None
        while line := self.rfile.readline(8192):
            parts = line.strip().split(maxsplit=2)
            if len(parts) < 2:
                return
            tag, operation = parts[:2]
            args = parts[2] if len(parts) == 3 else b""
            operation = operation.upper()
            ok = True
            if operation == b"CAPABILITY":
                self.wfile.write(b"* CAPABILITY IMAP4rev1\r\n")
            elif operation == b"LOGOUT":
                self.wfile.write(b"* BYE closing\r\n" + tag + b" OK logout\r\n")
                return
            elif operation == b"LOGIN" and account is None:
                username, _, password = args.partition(b" ")
                entry = self.server.accounts.get(
                    username.strip(b'"').decode("ascii")
                )
                if entry and hmac.compare_digest(
                    entry[1].get_secret_value().encode(), password.strip(b'"')
                ):
                    account = entry[0]
                else:
                    ok = False
            elif account is None:
                ok = False
            elif operation in {b"EXAMINE", b"SELECT"}:
                folder = account.folders.get(args.strip(b'"').decode("ascii"))
                if folder is None:
                    ok = False
                else:
                    self.wfile.write(
                        f"* FLAGS (\\Seen)\r\n* {len(folder)} EXISTS\r\n* OK [UIDVALIDITY 77] stable\r\n* OK [UIDNEXT {len(folder) + 1}] next\r\n".encode()
                    )
            elif operation == b"UID" and folder is not None:
                ok = self.uid(folder, args)
            elif operation != b"NOOP":
                ok = False
            self.wfile.write(
                tag + (b" OK done\r\n" if ok else b" NO unavailable\r\n")
            )

    def uid(self, folder: tuple[bytes, ...], args: bytes) -> bool:
        """Honor the production connector's bounded UID interval and literal requests."""
        if match := re.fullmatch(
            rb"SEARCH UID (\d{1,10}):(\d{1,10})", args, re.I
        ):
            lower = max(int(match[1]), 1)
            upper = min(int(match[2]), len(folder))
            if upper - lower >= 4096:
                return False
            values = b" ".join(str(n).encode() for n in range(lower, upper + 1))
            self.wfile.write(b"* SEARCH " + values + b"\r\n")
            return True
        if match := re.fullmatch(
            rb"FETCH (\d{1,10}) \(RFC822.SIZE BODY.PEEK\[\]\)", args, re.I
        ):
            uid = int(match[1])
            if not 1 <= uid <= len(folder):
                return False
            raw = folder[uid - 1]
            header = f"* {uid} FETCH (UID {uid} RFC822.SIZE {len(raw)} BODY[] {{{len(raw)}}}\r\n"
            self.wfile.write(header.encode() + raw + b")\r\n")
            return True
        return False


def certificates(directory: Path) -> tuple[ssl.SSLContext, Path]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(
            x509.BasicConstraints(ca=True, path_length=None), critical=True
        )
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName("localhost")]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_file = directory / "cert.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file = directory / "key.pem"
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_file, key_file)
    return context, cert_file
