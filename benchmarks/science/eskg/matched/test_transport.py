"""Synthetic ordering tests for native and official two-stage sessions."""

import unittest

from transport import exchange, fused


class FakeChannel:
    """Trace test transport events and reject premature query data."""

    def __init__(self) -> None:
        self.trace: list[str] = []

    def send(self, data: bytes) -> None:
        self.trace.append(data.decode())

    def seal(self) -> None:
        self.trace.append("seal")

    def finish(self, limit: int) -> bytes:
        self.trace.append("finish")
        return b"0"


class TransportTest(unittest.TestCase):
    def test_joint_seal(self) -> None:
        lexical, dense = FakeChannel(), FakeChannel()
        dense.trace = lexical.trace
        result = fused(
            lexical,
            dense,
            b"documents",
            b"vectors",
            lambda: dense.trace.append("clock"),
            lambda: b"query",
            lambda ranks: b"query-vector " + ranks,
        )
        self.assertEqual(result, b"0")
        self.assertEqual(
            dense.trace,
            [
                "documents",
                "seal",
                "vectors",
                "seal",
                "clock",
                "query",
                "finish",
                "query-vector 0",
                "finish",
            ],
        )

    def test_order(self) -> None:
        channel = FakeChannel()
        result = exchange(
            channel,
            b"docs",
            lambda: channel.trace.append("clock"),
            lambda: b"query",
        )
        self.assertEqual(result, b"0")
        self.assertEqual(
            channel.trace, ["docs", "seal", "clock", "query", "finish"]
        )


if __name__ == "__main__":
    unittest.main()
