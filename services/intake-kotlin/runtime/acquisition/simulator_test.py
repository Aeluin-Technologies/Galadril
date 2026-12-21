"""Negative controls for the isolated Gateway and HTTP feed fixture."""

import base64
import hashlib
import hmac
import re
import unittest
from pathlib import Path

from simulator import Fixture, Violation

_KEY = b"x" * 32
_POLL = "/internal/acquisition/poll"
_FINISH = "/internal/acquisition/finish"
_NOW = 1700000000


def _headers(path: str, nonce: int, receipt: str = "-") -> dict[str, str]:
    fields = {
        "worker": "worker",
        "replica": "replica",
        "time": str(_NOW),
        "nonce": f"{nonce:064x}",
        "receipt": receipt,
    }
    message = (
        f"galadril.acquisition.v1\nPOST\n{path}\nworker\nreplica\n"
        f"{_NOW}\n{nonce:064x}\n{receipt}\n{hashlib.sha256(b'').hexdigest()}"
    )
    fields["proof"] = hmac.new(_KEY, message.encode(), "sha256").hexdigest()
    return fields


class SimulatorTest(unittest.TestCase):
    """Keep the signed protocol oracle strict even on denied requests."""

    def test_signed_fields(self) -> None:
        """Reject a changed header, body, destination or stale proof."""
        for field in _headers(_POLL, 0):
            fields = _headers(_POLL, 0)
            fields[field] += "a"
            with self.assertRaises(Violation):
                Fixture(_KEY).post(_POLL, fields, b"", _NOW)
        for path, body, now in (
            (_POLL, b"x", _NOW),
            (_FINISH, b"", _NOW),
            (_POLL, b"", _NOW + 120),
            (_POLL, b"", _NOW - 120),
        ):
            with self.assertRaises(Violation):
                Fixture(_KEY).post(path, _headers(_POLL, 1), body, now)

    def _after_probe(self) -> Fixture:
        peer = Fixture(_KEY)
        fields = _headers(_POLL, 0)
        _, body, _ = peer.post(_POLL, fields, b"", _NOW)
        token = re.search(rb'"token":"([0-9a-f]{64})"', body)
        if token is None:
            self.fail("missing probe lease")
        peer.get("/weather")
        details = (
            b'{"id":"private-source-0","version":1,"token":"'
            + token[1]
            + b'","outcome":"success","identity":null}'
        )
        receipt = base64.urlsafe_b64encode(details).rstrip(b"=").decode()
        signed = _headers(_FINISH, 1, receipt)
        self.assertEqual(peer.post(_FINISH, signed, b"", _NOW)[0], 200)
        return peer

    def test_replay(self) -> None:
        """Even a signed poll is only valid once."""
        peer = self._after_probe()
        with self.assertRaises(Violation):
            peer.post(_POLL, _headers(_POLL, 0), b"", _NOW)
        denied = peer.post(_POLL, _headers(_POLL, 2), b"", _NOW)
        self.assertEqual(denied[0], 403)

    def test_snapshot_families(self) -> None:
        """Each non-HTTP driver occupies one slot with its own selection."""
        peer = self._after_probe()
        peer.post(_POLL, _headers(_POLL, 2), b"", _NOW)
        peer.post(_POLL, _headers(_POLL, 3), b"", _NOW)
        _, body, _ = peer.post(_POLL, _headers(_POLL, 4), b"", _NOW)
        self.assertEqual(body.count(b'"family":"infrastructure"'), 26)
        matrix = Path("platform/ingestion/catalog/readers.tsv")
        qualified: set[tuple[str, str]] = set()
        for row in matrix.read_text().splitlines()[1:]:
            driver, family, _, _, _, simulator, _ = row.split("\t")
            if simulator == "both":
                qualified.add((driver, family))
        pattern = r'"driver":"([a-z0-9-]+)","family":"([a-z]+)"'
        offered = [(m[1], m[2]) for m in re.finditer(pattern, body.decode())]
        self.assertEqual(len(offered), 32)
        self.assertEqual(set(offered), qualified)
        for driver, family in (
            ("opcua", "industrial"),
            ("camera", "edge"),
            ("geojson", "earth"),
            ("rte", "transport"),
            ("press", "finance"),
            ("plugin", "plugin"),
        ):
            expected = (
                f'"selection":"{driver}","driver":"{driver}",'
                f'"family":"{family}"'
            )
            self.assertEqual(body.count(expected.encode()), 1)
            with self.assertRaises(Violation):
                peer.get("/" + driver)

    def test_no_lease(self) -> None:
        """Neither an unleased read nor a signed orphan receipt is valid."""
        peer = Fixture(_KEY)
        with self.assertRaises(Violation):
            peer.get("/weather")
        with self.assertRaises(Violation):
            peer.post(_FINISH, _headers(_FINISH, 0), b"", _NOW)

    def test_scoped_read(self) -> None:
        """One lease permits one profile read, never another destination."""
        peer = Fixture(_KEY)
        status, _, _ = peer.post(_POLL, _headers(_POLL, 0), b"", _NOW)
        self.assertEqual(status, 200)
        with self.assertRaises(Violation):
            peer.get("/future")
        self.assertEqual(peer.get("/weather")[0], 200)
        with self.assertRaises(Violation):
            peer.get("/weather")
        with self.assertRaises(Violation):
            peer.post(_FINISH, _headers(_FINISH, 1), b"", _NOW)


if __name__ == "__main__":
    unittest.main()
