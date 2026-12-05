"""Check Scribe's request and response contract with the Python worker."""

import asyncio
import gzip
import unittest
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import asynccontextmanager
from unittest.mock import patch

import httpx
from galadril_sandbox.contracts import ExecutionRequest
from galadril_scribe.sandbox import Sandbox, SandboxFailure

_SOCKET_PATH = "/run/galadril-python/execute.sock"
_RESPONSE_LIMIT = 524288
_COMPLETED = (
    b'{"status":"completed","text":"fixture","libraries":'
    b'[{"name":"pillow","version":"10.0"}]}'
)


class _TrackedStream(httpx.AsyncByteStream):
    def __init__(self, *chunks: bytes) -> None:
        self.chunks = chunks
        self.reads = 0
        self.closes = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self.chunks:
            self.reads += 1
            yield chunk

    async def aclose(self) -> None:
        self.closes += 1


@asynccontextmanager
async def _sandbox(
    respond: Callable[[httpx.Request], httpx.Response],
) -> AsyncGenerator[Sandbox]:
    with patch(
        "galadril_scribe.sandbox.httpx.AsyncHTTPTransport",
        return_value=httpx.MockTransport(respond),
    ) as transport:
        async with Sandbox(socket_path=_SOCKET_PATH) as sandbox:
            transport.assert_called_once_with(uds=_SOCKET_PATH)
            yield sandbox


class SandboxTransportTest(unittest.IsolatedAsyncioTestCase):
    async def test_accepts_response_at_byte_limit(self) -> None:
        stream = _TrackedStream(
            _COMPLETED, b" " * (_RESPONSE_LIMIT - len(_COMPLETED))
        )
        code = "import numpy.linalg\nfrom PIL import Image\nimport fractions\n"

        def respond(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.url, "http://python-sandbox/execute")
            self.assertEqual(request.headers["accept-encoding"], "identity")
            self.assertEqual(
                ExecutionRequest.model_validate_json(request.content),
                ExecutionRequest(
                    code=code, libraries=("numpy", "pandas", "pillow")
                ),
            )
            return httpx.Response(200, stream=stream)

        async with _sandbox(respond) as sandbox:
            result = await sandbox.evaluate(code, ("pandas", "numpy"))

        self.assertEqual(result.text, "fixture")
        self.assertEqual(
            [(library.name, library.version) for library in result.libraries],
            [("pillow", "10.0")],
        )
        self.assertEqual(stream.reads, 2)
        self.assertEqual(stream.closes, 1)

    async def test_aborts_response_over_byte_limit(self) -> None:
        stream = _TrackedStream(b" " * _RESPONSE_LIMIT, b"x", b"unread")

        def respond(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, stream=stream)

        async with _sandbox(respond) as sandbox:
            with self.assertRaisesRegex(
                SandboxFailure, "^Sandbox output exceeds limit$"
            ):
                await sandbox.evaluate("1")

        self.assertEqual(stream.reads, 2)
        self.assertEqual(stream.closes, 1)

    async def test_rejects_encoded_response_before_reading(self) -> None:
        stream = _TrackedStream(gzip.compress(_COMPLETED))

        def respond(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, headers={"content-encoding": "gzip"}, stream=stream
            )

        async with _sandbox(respond) as sandbox:
            with self.assertRaisesRegex(
                SandboxFailure, "^Sandbox output encoding rejected$"
            ):
                await sandbox.evaluate("1")

        self.assertEqual(stream.reads, 0)
        self.assertEqual(stream.closes, 1)

    async def test_rejects_worker_failure_without_reading_body(self) -> None:
        stream = _TrackedStream(b"opaque worker error")

        def respond(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, stream=stream)

        async with _sandbox(respond) as sandbox:
            with self.assertRaisesRegex(
                SandboxFailure, "^Sandbox unavailable$"
            ):
                await sandbox.evaluate("1")

        self.assertEqual(stream.reads, 0)
        self.assertEqual(stream.closes, 1)

    async def test_rejects_invalid_worker_result(self) -> None:
        stream = _TrackedStream(b'{"status":"completed","text":[]}')

        def respond(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, stream=stream)

        async with _sandbox(respond) as sandbox:
            with self.assertRaisesRegex(
                SandboxFailure, "^Sandbox execution failed$"
            ):
                await sandbox.evaluate("1")

        self.assertEqual(stream.closes, 1)

    async def test_closes_response_when_caller_cancels(self) -> None:
        reading = asyncio.Event()
        completed = asyncio.Event()

        class PendingStream(_TrackedStream):
            async def __aiter__(self) -> AsyncIterator[bytes]:
                reading.set()
                await completed.wait()
                yield _COMPLETED

        stream = PendingStream()

        def respond(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, stream=stream)

        async with _sandbox(respond) as sandbox:
            task = asyncio.create_task(sandbox.evaluate("1"))
            try:
                await asyncio.wait_for(reading.wait(), timeout=5)
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

        self.assertEqual(stream.closes, 1)


if __name__ == "__main__":
    unittest.main()
