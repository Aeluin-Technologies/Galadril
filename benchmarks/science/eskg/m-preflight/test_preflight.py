"""Synthetic array, publication and profile regressions. No corpus access."""

import hashlib
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout

from preflight import Frame, Release, inspect_stream, main

SAMPLE = {
    "question_id": "private",
    "question_type": "private",
    "question": 'escape \\"}{北',
    "question_date": "2025/03/02 (Sun) 12:00",
    "answer": "private",
    "answer_session_ids": ["one"],
    "haystack_session_ids": ["one"],
    "haystack_dates": ["2025/03/02 (Sun) 11:00"],
    "haystack_sessions": [[{"role": "user", "content": "private"}]],
}


def release(data: bytes, rows: int = 1) -> Release:
    """Bind the entire synthetic input independently of parsing."""
    return Release(len(data), hashlib.sha256(data).hexdigest(), rows)


class Verification(unittest.TestCase):
    """Check exact framing, integrity gates and absence of partial output."""

    def test_partitions(self) -> None:
        """All uniform splits preserve braces, escapes and multi-byte characters."""
        values = [SAMPLE, {"content": ['"{}', "\\", "\n", "北", {"nested": 2}]}]
        parts = [json.dumps(v, ensure_ascii=False).encode() for v in values]
        data = b"[\n" + b",\r\n ".join(parts) + b"\n]"
        for step in range(1, len(data) + 1):
            frame = Frame()
            actual = [
                raw
                for pos in range(0, len(data), step)
                for raw in frame.feed(data[pos : pos + step])
            ]
            frame.finish()
            self.assertEqual(parts, actual)

    def test_aggregate(self) -> None:
        """Only summary counts may leave the grader."""
        data = json.dumps([SAMPLE]).encode()
        result = inspect_stream(io.BytesIO(data), release(data))
        self.assertIn("histories 1 answerable 1 abstention 0", result)
        self.assertIn(
            "minimum occupied across histories before tokens 1025", result
        )
        self.assertNotIn("private", result)

    def test_integrity(self) -> None:
        """Reject wrong length, digest or count independently."""
        data = json.dumps([SAMPLE]).encode()
        for pin in [
            release(data + b" "),
            release(data[:-1]),
            release(bytes(len(data))),
            release(data, 2),
        ]:
            with self.assertRaises(ValueError):
                inspect_stream(io.BytesIO(data), pin)

    def test_invalid_inputs(self) -> None:
        """Reject truncation, invalid syntax, malformed references and unknown keys."""
        row = json.dumps(SAMPLE).encode()
        for data in [
            b"[]",
            b"[" + row,
            b"[" + row + b",]",
            b"[" + row + row + b"]",
            b"[" + row + b"]x",
            b"[\v" + row + b"]",
            b'[{"open":"}',
            b"[{}]",
            json.dumps([dict(SAMPLE, haystack_dates=[])]).encode(),
            json.dumps([dict(SAMPLE, answer_session_ids=["other"])]).encode(),
            json.dumps([dict(SAMPLE, unexpected=True)]).encode(),
        ]:
            with self.assertRaises(ValueError):
                inspect_stream(io.BytesIO(data), release(data))
        with self.assertRaises(ValueError):
            Frame(limit=3).feed(b'[{"abc":1}]')

    def test_silent_rejection(self) -> None:
        """Reject a wrong pin without printing private values or partial metrics."""
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = main(io.BytesIO(json.dumps([SAMPLE]).encode()))
        self.assertNotEqual(status, 0)
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(err.getvalue(), "M preflight failed\n")


if __name__ == "__main__":
    unittest.main()
