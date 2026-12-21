"""Private acquisition peer. Only the two loopback listeners consume requests."""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from select import select
from typing import ClassVar

_POLL = "/internal/acquisition/poll"
_FINISH = "/internal/acquisition/finish"
_VERSION = "galadril.acquisition.v1"
_PAYLOAD = b'{"value":"private-feed-canary"}'
_WORK = Path("/fixture")
_PORT = 8765


class Violation(Exception):
    """Stop the fixture on any unexpected interaction without logging inputs."""


@dataclass(frozen=True)
class _Step:
    slot: int = 0
    version: int = 1
    feed: int = 200
    finish: int = 200
    probe: bool = False
    poll: int = 200
    forged: bool = False
    removed: bool = False


# Saturate all 32 slots, reconfigure them, drop the complete desired set
# and bring the same sources back. A probe must never transfer bytes.
_PLAN = (
    _Step(probe=True),
    _Step(poll=403),
    _Step(forged=True),
    *(_Step(slot) for slot in range(32)),
    *(_Step(slot=-1) for _ in range(7)),
    *(_Step(slot, 2) for slot in range(32)),
    _Step(removed=True),
    _Step(version=3, feed=302),
    _Step(version=3, feed=404),
    _Step(version=3, feed=503),
    _Step(version=3, finish=409),
    _Step(version=3),
    _Step(removed=True),
)


def _json(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode()


def _hash(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


@dataclass(frozen=True)
class _Sample:
    driver: str
    family: str
    selection: str
    source: bytes
    projection: bytes | None = None

    @property
    def connection(self) -> str:
        return "local" if self.driver == "http" else self.driver


_WEATHER = _Sample("http", "infrastructure", "weather", _PAYLOAD)
_FUTURE = _Sample("http", "infrastructure", "future", _PAYLOAD)
_IMAGE = b"a" * 64
_SNAPSHOTS = {
    26: _Sample(
        "opcua",
        "industrial",
        "opcua",
        b'{"driver":"opcua","operation":"read-value-good",'
        b'"channel":"opcua","sequence":1,"value":42}',
    ),
    27: _Sample(
        "camera",
        "edge",
        "camera",
        b'{"name":"camera","captured":123,"sha256":"'
        + _IMAGE
        + b'","bytes":64000,"media_type":"image/jpeg"}',
        b'{"name":"camera","driver":"camera","media_type":"image/jpeg","sha256":"'
        + _IMAGE
        + b'","bytes":64000,"captured":123}',
    ),
    28: _Sample(
        "geojson",
        "earth",
        "geojson",
        b'{"type":"Feature","id":"scene-2","geometry":{"type":"Point",'
        b'"coordinates":[10,20]},"properties":{"datetime":"2024-02-29T04:30:00Z"}}',
    ),
    29: _Sample(
        "rte",
        "transport",
        "rte",
        b'[{"date_heure":"2026-01-01T01:00:00+01:00","consommation":42001}]',
    ),
    30: _Sample(
        "press",
        "finance",
        "press",
        b'{"version":"https://jsonfeed.org/version/1.1","title":"News",'
        b'"items":[{"id":"release","content_text":"private-feed-canary"}]}',
    ),
    31: _Sample(
        "plugin", "plugin", "plugin", b'{"reading":"private-feed-canary"}'
    ),
}


def _sample(slot: int, version: int) -> _Sample:
    return _SNAPSHOTS.get(slot, _FUTURE if version == 2 else _WEATHER)


def _jobs(step: _Step, token: str) -> bytes:
    return _json(
        [
            {
                "id": f"private-source-{slot}",
                "version": step.version,
                "connection": sample.connection,
                "selection": sample.selection,
                "driver": sample.driver,
                "family": sample.family,
                "token": token if step.slot == slot else "",
                "probe": step.probe,
                "maxBytes": 4096,
            }
            for slot in range(1 if step.probe else 32)
            for sample in (_sample(slot, step.version),)
        ]
    )


class Fixture:
    """Single-threaded oracle. Each issued lease allows one read and receipt."""

    def __init__(self, key: bytes) -> None:
        self._key = key
        self._seen: set[str] = set()
        self._replica = ""
        self._index = 0
        self._token = ""
        self._read = False
        self._start = 0.0
        self._first = 0.0
        self._latencies: list[float] = []

    def _sign(self, *fields: str) -> str:
        data = "\n".join((_VERSION, *fields)).encode("ascii")
        return hmac.new(self._key, data, "sha256").hexdigest()

    def _verify(
        self, path: str, fields: dict[str, str], body: bytes, now: int
    ) -> None:
        worker = fields["worker"]
        replica = fields["replica"]
        stamp = fields["time"]
        nonce = fields["nonce"]
        expected = self._sign(
            "POST",
            path,
            worker,
            replica,
            stamp,
            nonce,
            fields["receipt"],
            _hash(body),
        )
        if (
            worker != "worker"
            or not re.fullmatch("[a-z][a-z0-9_-]{0,62}", replica)
            or (self._replica and replica != self._replica)
            or not re.fullmatch("[0-9]{10}", stamp)
            or abs(int(stamp) - now) > 30
            or not re.fullmatch("[0-9a-f]{64}", nonce)
            or nonce in self._seen
            or len(self._seen) >= 512
            or not hmac.compare_digest(fields["proof"], expected)
        ):
            raise Violation
        self._seen.add(nonce)
        self._replica = replica

    def post(
        self, path: str, fields: dict[str, str], body: bytes, now: int
    ) -> tuple[int, bytes, str]:
        """Authenticate before changing the workload schedule or lease state."""
        self._verify(path, fields, body, now)
        receipt = fields["receipt"]
        if path == _POLL and receipt == "-" and not body and not self._token:
            status, reply, forged = self._poll()
        elif path == _FINISH and self._token and self._read:
            status = self._finish(receipt, body)
            reply, forged = b"", False
        else:
            raise Violation
        proof = self._sign(str(status), fields["proof"], _hash(reply))
        return status, reply, "0" * 64 if forged else proof

    def _poll(self) -> tuple[int, bytes, bool]:
        if self._index == len(_PLAN):
            if self._latencies:
                self._report()
            return 200, b"[]", False
        step = _PLAN[self._index]
        self._index += 1
        if step.poll != 200:
            return step.poll, b"", False
        if step.removed:
            return 200, b"[]", False
        if step.slot == -1:
            return 200, _jobs(step, ""), False
        token = secrets.token_hex(32)
        if not step.forged:
            self._token = token
            self._start = time.monotonic()
            if not self._first:
                self._first = self._start
                print(f"first_ms={time.time_ns() // 1_000_000}", flush=True)
        return 200, _jobs(step, token), step.forged

    def get(self, path: str) -> tuple[int, bytes]:
        """Require exactly one read at the profile for the current version."""
        if not self._token or self._read:
            raise Violation
        step = _PLAN[self._index - 1]
        sample = _sample(step.slot, step.version)
        if path != "/" + sample.selection:
            raise Violation
        self._read = True
        return step.feed, sample.source if step.feed == 200 else b""

    def _finish(self, receipt: str, body: bytes) -> int:
        step = _PLAN[self._index - 1]
        outcomes = {
            200: "success",
            302: "rejected",
            404: "absent",
            503: "retry",
        }
        capture = step.feed == 200 and not step.probe
        sample = _sample(step.slot, step.version)
        output = sample.projection or sample.source
        expected = _json(
            {
                "id": f"private-source-{step.slot}",
                "version": step.version,
                "token": self._token,
                "outcome": outcomes[step.feed],
                "identity": _hash(output) if capture else None,
            }
        )
        encoded = base64.urlsafe_b64encode(expected).rstrip(b"=")
        if not hmac.compare_digest(receipt.encode(), encoded) or body != (
            output if capture else b""
        ):
            raise Violation
        self._latencies.append(1000 * (time.monotonic() - self._start))
        self._token = ""
        self._read = False
        return step.finish

    def _report(self) -> None:
        ordered = sorted(self._latencies)
        count = len(ordered)
        summary = " ".join(
            f"p{q}_ms={ordered[(count * q - 1) // 100]:.2f}"
            for q in (50, 95, 99)
        )
        rate = count / (time.monotonic() - self._first)
        print(f"leases={count} {summary} leases_per_s={rate:.2f}", flush=True)
        self._latencies.clear()


class _Handler(BaseHTTPRequestHandler):
    fixture: ClassVar[Fixture]
    timeout = 4

    def log_message(self, format: str, *args: object) -> None:
        """Suppress request lines, headers and exception text."""

    def reply(self, status: int, body: bytes, proof: str = "") -> None:
        """Send a bounded body with no credentials or diagnostic context."""
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        if proof:
            self.send_header("x-acquisition-proof", proof)
        if status == 302:
            self.send_header("Location", "/forbidden")
        self.end_headers()
        if body:
            self.wfile.write(body)


class _Gateway(_Handler):
    def do_POST(self) -> None:
        """Accept only a complete signed request with unique headers."""
        fields: dict[str, str] = {}
        for name in ("worker", "replica", "time", "nonce", "receipt", "proof"):
            values = self.headers.get_all("x-acquisition-" + name, [])
            if len(values) != 1 or len(values[0]) > 1024:
                raise Violation
            fields[name] = values[0]
        size = int(self.headers["Content-Length"])
        if not 0 <= size <= 4096 or "Transfer-Encoding" in self.headers:
            raise Violation
        data = self.rfile.read(size)
        if len(data) != size:
            raise Violation
        self.reply(
            *self.fixture.post(self.path, fields, data, int(time.time()))
        )


class _Feed(_Handler):
    def do_GET(self) -> None:
        """Reject leaked worker authentication and unexpected destinations."""
        if any(
            key.lower().startswith(("authorization", "x-acquisition-"))
            for key in self.headers
        ):
            raise Violation
        self.reply(*self.fixture.get(self.path))


class _Server(HTTPServer):
    def handle_error(self, request: object, client_address: object) -> None:
        """Never print a failed peer's inputs or let a violation pass."""
        raise SystemExit("fixture rejected request") from None


def _main() -> None:
    key = secrets.token_bytes(32)
    _Handler.fixture = Fixture(key)
    directory = _WORK / "config"
    directory.mkdir(mode=0o700)
    profiles = [
        {
            "connection": sample.connection,
            "selection": sample.selection,
            "driver": sample.driver,
            "host": "127.0.0.1",
            "port": _PORT,
            "path": "/" + sample.selection,
            "timeoutMillis": 2000,
            "username": "",
            "credential": "",
            "maxBytes": 4096,
        }
        for sample in (_WEATHER, _FUTURE, *_SNAPSHOTS.values())
    ]
    profile = {
        "worker": "worker",
        "gateway": "http://127.0.0.1:8081",
        "profiles": profiles,
    }
    os.umask(0o377)
    (directory / "worker-key").write_bytes(key)
    (directory / "profile.json").write_bytes(_json(profile))
    with (
        _Server(("127.0.0.1", 8081), _Gateway) as gateway,
        _Server(("127.0.0.1", _PORT), _Feed) as feed,
    ):
        print("ready", flush=True)
        while True:
            readable, _, _ = select([gateway, feed], [], [])
            for server in readable:
                server.handle_request()


if __name__ == "__main__":
    _main()
