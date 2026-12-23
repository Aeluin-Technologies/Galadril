"""Lossless chunking and isolated peer contracts."""

import csv
import io
import unittest
from http.client import HTTPConnection

from science.contracts import Observation, csv_bytes
from science.transport import Chunk, chunks, opcua_snapshot, serve_http


def sample(index: int) -> Observation:
    return Observation(
        index=index, timestamp=str(index), values=(("x0", "2.300"), ("x1", ""))
    )


def get(
    port: int, token: str, path: str = "/snapshot.csv"
) -> tuple[int, bytes]:
    client = HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        client.request(
            "GET", path, headers={"Authorization": f"Bearer {token}"}
        )
        response = client.getresponse()
        return response.status, response.read()
    finally:
        client.close()


class TransportTest(unittest.TestCase):
    def test_collector_requires_one_lossless_integer(self) -> None:
        for value in ("-2147483648", "0", "2147483647"):
            row = Observation(7, "1.25", (("x0", ""), ("x9", value)))
            self.assertEqual(
                opcua_snapshot(row),
                (
                    '{"driver":"opcua","operation":"read-value-good",'
                    '"channel":"x9","sequence":7,"value":' + value + "}"
                ).encode(),
            )
        for value in (
            "",
            "True",
            "0.5",
            "00",
            "-0",
            "2147483648",
            "-2147483649",
        ):
            with self.assertRaises(ValueError):
                opcua_snapshot(Observation(7, "1.25", (("x0", value),)))
        with self.assertRaises(ValueError):
            opcua_snapshot(Observation(7, "1.25", (("x0", "1"), ("x1", "2"))))

    def test_gateway_envelope_retains_text_and_order(self) -> None:
        rows = (sample(0), sample(1))
        one = Chunk(rows[:1], envelope=True)
        parts = list(chunks(rows, max_bytes=len(one.payload), envelope=True))
        self.assertEqual(len(parts), 2)
        self.assertEqual(parts[0], one)
        self.assertNotEqual(one.sha256, Chunk(rows[:1]).sha256)
        self.assertEqual(
            list(csv.reader(io.StringIO(parts[1].payload.decode()))),
            [
                ["content", "encoding"],
                ['{"index":1,"timestamp":"1","x0":"2.300","x1":""}', "utf-8"],
            ],
        )
        with self.assertRaises(ValueError):
            list(chunks(rows, max_bytes=len(one.payload) - 1, envelope=True))

    def test_schema_change_at_boundary_rejected(self) -> None:
        changed = Observation(index=1, timestamp="1", values=(("x2", "0"),))
        for envelope in (False, True):
            with self.assertRaises(ValueError):
                list(
                    chunks([sample(0), changed], max_rows=1, envelope=envelope)
                )

    def test_all_byte_boundaries(self) -> None:
        rows = tuple(sample(i) for i in range(8, 19))
        for cap in range(len(csv_bytes(rows[-1:])), len(csv_bytes(rows)) + 1):
            parts = list(chunks(rows, max_bytes=cap, max_rows=3))
            self.assertEqual(
                [r for part in parts for r in part.rows], list(rows)
            )
            for part in parts:
                self.assertLessEqual(len(part.payload), cap)
                self.assertLessEqual(len(part.rows), 3)
                self.assertEqual(part.payload, csv_bytes(part.rows))
        with self.assertRaises(ValueError):
            list(chunks(rows, max_bytes=1))

    def test_continuity_crosses_chunks(self) -> None:
        for index in [1, 2, 4]:
            with self.assertRaises(ValueError):
                list(chunks([sample(2), sample(index)], max_rows=1))

    def test_retry_and_isolation(self) -> None:
        first, second = Chunk((sample(0),)), Chunk((sample(1),))
        with serve_http(first) as left, serve_http(second) as right:
            token = str(left.profile("local", "batch")["credential"])
            self.assertNotIn(token, repr(left))
            for _ in range(2):
                self.assertEqual(get(left.port, token), (200, first.payload))
            self.assertEqual(get(right.port, token), (403, b""))
            self.assertEqual(get(left.port, token, "/truth"), (403, b""))


if __name__ == "__main__":
    unittest.main()
