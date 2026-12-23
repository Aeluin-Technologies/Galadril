"""Private HTTP snapshot and byte-transparent loopback Gateway transport."""

import asyncio
import hmac
import re
import sys
from pathlib import Path

_SOCKET = "/relay/ipc/control"
_FEED = Path("/data/current")
_LIMIT = 1_048_576


def reply(request: bytes, snapshot: bytes) -> bytes | None:
    """Serve exactly one immutable CSV for a single matching bearer."""
    token, _, content = snapshot.partition(b"\n")
    lines = request.split(b"\r\n")
    headers = [
        value.strip()
        for line in lines[1:]
        for name, _, value in (line.partition(b":"),)
        if name.strip().lower() == b"authorization"
    ]
    if (
        lines[0] != b"GET /snapshot.csv HTTP/1.1"
        or not re.fullmatch(rb"[A-Za-z0-9_-]{43}", token)
        or len(headers) != 1
        or not hmac.compare_digest(headers[0], b"Bearer " + token)
    ):
        return None
    return content


async def _serve(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> None:
    try:
        async with asyncio.timeout(6):
            request = await reader.readuntil(b"\r\n\r\n")
            body = reply(request, await asyncio.to_thread(_FEED.read_bytes))
            status = "403 Forbidden" if body is None else "200 OK"
            payload = body or b""
            writer.write(
                (
                    f"HTTP/1.1 {status}\r\nContent-Type: text/csv\r\n"
                    f"Content-Length: {len(payload)}\r\n"
                    "Cache-Control: no-store\r\nConnection: close\r\n\r\n"
                ).encode()
                + payload
            )
            await writer.drain()
    except (
        OSError,
        TimeoutError,
        asyncio.IncompleteReadError,
        asyncio.LimitOverrunError,
    ):
        return
    finally:
        writer.close()


async def _pipe(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> None:
    while True:
        async with asyncio.timeout(60):
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    writer.write_eof()


async def _relay(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> None:
    # Each endpoint has a single fixed destination. Only Gateway and Camel
    # know the workload key and verify the unmodified requests and replies.
    try:
        async with asyncio.timeout(4):
            if writer.get_extra_info("sockname") == _SOCKET:
                source, target = await asyncio.open_connection(
                    "127.0.0.1", 8081
                )
            else:
                source, target = await asyncio.open_unix_connection(_SOCKET)
        try:
            async with asyncio.TaskGroup() as group:
                group.create_task(_pipe(reader, target))
                group.create_task(_pipe(source, writer))
        finally:
            target.close()
    except* (OSError, TimeoutError):
        pass
    finally:
        writer.close()


async def _run(role: str) -> None:
    if role == "gateway":
        async with await asyncio.start_unix_server(
            _relay, path=_SOCKET
        ) as control:
            await control.serve_forever()
    elif role == "feed":
        async with (
            await asyncio.start_server(_relay, "127.0.0.1", 8081) as control,
            await asyncio.start_server(
                _serve, "127.0.0.1", 18091, limit=8192
            ) as feed,
        ):
            await asyncio.gather(control.serve_forever(), feed.serve_forever())
    else:
        raise ValueError("Unexpected peer role")


def _publish() -> None:
    data = sys.stdin.buffer.read(_LIMIT + 45)
    token, _, body = data.partition(b"\n")
    if (
        not re.fullmatch(rb"[A-Za-z0-9_-]{43}", token)
        or not 1 <= len(body) <= _LIMIT
    ):
        raise ValueError("Invalid snapshot")
    temporary = _FEED.with_name("pending")
    with temporary.open("xb") as stream:
        stream.write(data)
    temporary.replace(_FEED)


if __name__ == "__main__":
    if sys.argv[1] == "publish":
        _publish()
    else:
        asyncio.run(_run(sys.argv[1]))
