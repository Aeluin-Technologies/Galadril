"""No transport retry may admit a malformed carrier."""

import unittest
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from eskg.incrml.ranges import delay, download_span


class Broken(httpx.SyncByteStream):
    """Emit part of a span and then fail before the final byte."""

    def __iter__(self) -> Iterator[bytes]:
        yield b"x" * (256 << 10)
        raise httpx.ReadError("interrupted")


class RetryTest(unittest.TestCase):
    def exercise(
        self,
        replies: list[httpx.Response | httpx.TransportError],
        waits: list[float],
        size: int = 4,
    ) -> bytes:
        def reply(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.headers["range"], f"bytes=2-{size + 1}")
            item = replies.pop(0)
            if isinstance(item, httpx.TransportError):
                raise item
            return item

        with (
            TemporaryDirectory() as folder,
            httpx.Client(transport=httpx.MockTransport(reply)) as client,
        ):
            scratch = Path(folder) / "test"
            scratch.write_bytes(b"XX" + b"." * size + b"YY")
            download_span(
                client,
                "https://zenodo.org/test",
                scratch,
                size + 4,
                (2, size + 2),
                waits.append,
            )
            return scratch.read_bytes()

    def ok(self, size: int = 4) -> httpx.Response:
        return httpx.Response(
            206,
            headers={"content-range": f"bytes 2-{size + 1}/{size + 4}"},
            stream=httpx.ByteStream(b"o" * size),
        )

    def test_retry_after_and_backoff(self) -> None:
        for code in (429, 500, 502, 503, 504):
            waits: list[float] = []
            self.assertEqual(
                self.exercise(
                    [
                        httpx.Response(code, headers={"retry-after": "9"}),
                        httpx.ReadTimeout("late"),
                        self.ok(),
                    ],
                    waits,
                ),
                b"XXooooYY",
            )
            self.assertEqual(waits, [9, 4])
        self.assertEqual(delay(0, "Thu, 01 Jan 1970 00:01:00 GMT", 10), 50)

    def test_partial_read_overwritten(self) -> None:
        size = (256 << 10) + 1
        response = httpx.Response(
            206,
            headers={"content-range": f"bytes 2-{size + 1}/{size + 4}"},
            stream=Broken(),
        )
        self.assertEqual(
            self.exercise([response, self.ok(size)], [], size),
            b"XX" + b"o" * size + b"YY",
        )

    def test_retry_budget(self) -> None:
        waits: list[float] = []
        with self.assertRaises(RuntimeError):
            self.exercise([httpx.Response(503) for _ in range(4)], waits)
        self.assertEqual(waits, [2, 4, 8])

    def test_refuse_other_errors(self) -> None:
        for item in (
            httpx.ConnectError("refused"),
            httpx.Response(403),
            httpx.Response(206),
            httpx.Response(429, headers={"retry-after": "600"}),
            httpx.Response(500, headers={"retry-after": "bad"}),
            httpx.Response(
                206,
                headers={"content-range": "bytes 2-5/8"},
                stream=httpx.ByteStream(b"abc"),
            ),
        ):
            waits: list[float] = []
            with self.assertRaises(
                (ValueError, RuntimeError, httpx.ConnectError)
            ):
                self.exercise([item], waits)
            self.assertFalse(waits)


if __name__ == "__main__":
    unittest.main()
