"""Private acquisition adapter for one operator-approved immutable snapshot."""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from hashlib import sha256
from hmac import compare_digest


@dataclass(frozen=True, slots=True, init=False)
class SnapshotApp:
    """Serve one exact representation to a dedicated Intake worker via WSGI.

    Construct outside the request loop from reviewed bytes, their independently
    pinned lowercase SHA-256 and a unique high-entropy worker bearer credential.
    Invalid pins, sizes or credentials raise ValueError. Terminate HTTPS at a
    private proxy that rejects duplicate headers and limits request sizes.
    Replace the instance on rotation. Never share credentials between grants.
    """

    _payload: bytes = field(repr=False)
    _authorization: bytes = field(repr=False)

    def __init__(self, payload: bytes, digest: str, credential: str) -> None:
        if (
            type(payload) is not bytes
            or not 1 <= len(payload) <= 8_388_608
            or sha256(payload).hexdigest() != digest
            or not re.fullmatch(r"[a-zA-Z0-9._~+/-]{43,256}={0,2}", credential)
        ):
            raise ValueError("Invalid acquisition snapshot or credential")
        authorization = sha256(f"Bearer {credential}".encode("ascii")).digest()
        object.__setattr__(self, "_payload", payload)
        object.__setattr__(self, "_authorization", authorization)

    def __call__(
        self,
        environ: Mapping[str, object],
        start_response: Callable[[str, list[tuple[str, str]]], object],
    ) -> tuple[bytes, ...]:
        """Answer only the worker's fixed GET. Propagate transport failures."""
        header = environ.get("HTTP_AUTHORIZATION")
        allowed = (
            environ.get("REQUEST_METHOD") == "GET"
            and environ.get("PATH_INFO") == "/snapshot"
            and environ.get("QUERY_STRING", "") == ""
            and isinstance(header, str)
            and header.isascii()
            and len(header) <= 265
            and compare_digest(
                sha256(header.encode("ascii")).digest(), self._authorization
            )
        )
        headers = [("Cache-Control", "no-store")]
        if not allowed:
            start_response("403 Forbidden", [*headers, ("Content-Length", "0")])
            return ()
        start_response(
            "200 OK",
            [
                *headers,
                ("Content-Length", str(len(self._payload))),
                ("Content-Type", "application/octet-stream"),
            ],
        )
        return (self._payload,)
