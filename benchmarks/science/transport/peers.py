"""Single snapshot listeners on isolated test loopback only."""

import hmac
import re
import secrets
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

from science.transport.batches import Chunk

_HOST = "127.0.0.1"
_PATH = "/snapshot.csv"


@dataclass(frozen=True, slots=True)
class Endpoint:
    """Operator-only HTTP profile. Never include it in evidence or logs."""

    port: int
    _token: str = field(repr=False)

    def profile(self, connection: str, selection: str) -> dict[str, str | int]:
        """Resolve this peer under two reviewed logical aliases."""
        if any(
            not re.fullmatch("[a-z][a-z0-9_-]{0,62}", name)
            for name in (connection, selection)
        ):
            raise ValueError("Invalid operator alias")
        return {
            "driver": "http",
            "host": _HOST,
            "port": self.port,
            "path": _PATH,
            "username": "",
            "credential": self._token,
            "timeoutMillis": 5000,
            "connection": connection,
            "selection": selection,
            "maxBytes": 8388608,
        }


@contextmanager
def serve_http(
    chunk: Chunk, *, port: int = 0, token: str | None = None
) -> Generator[Endpoint, None, None]:
    """Expose one immutable representation until the caller closes the peer."""
    credential = secrets.token_urlsafe(32) if token is None else token
    if not re.fullmatch("[A-Za-z0-9_-]{32,128}", credential):
        raise ValueError("Invalid bearer")
    expected = f"Bearer {credential}".encode("ascii")

    class Handler(BaseHTTPRequestHandler):
        timeout = 3

        def log_message(self, format: str, *args: object) -> None:
            """Never echo request metadata."""

        def do_GET(self) -> None:
            """Accept only the exact path and a single operator credential."""
            auth = self.headers.get_all("Authorization", [])
            allowed = (
                self.path == _PATH
                and len(auth) == 1
                and hmac.compare_digest(auth[0].encode("utf-8"), expected)
            )
            body = chunk.payload if allowed else b""
            self.send_response(200 if allowed else 403)
            self.send_header("Content-Type", "text/csv")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with HTTPServer((_HOST, port), Handler) as server:
        thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield Endpoint(server.server_port, credential)
        finally:
            server.shutdown()
            thread.join()
