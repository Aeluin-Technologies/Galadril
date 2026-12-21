"""Private, serialized operator RPC over protected Unix sockets."""

import asyncio
import os
import stat
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from science.isolation.model import Check, Probe, Receipt, TenantPort


class _Message(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, hide_input_in_errors=True
    )


class _Request(_Message):
    tenant: str = Field(min_length=1, max_length=128)
    action: Literal[
        "prepare", "submit", "interrupt", "resume", "inspect", "close"
    ]
    probe: Probe | None = None
    batch: int | None = Field(default=None, ge=0, lt=1024)
    other: str | None = Field(default=None, min_length=1, max_length=128)


class _Reply(_Message):
    tenant: str
    closed: bool = False
    receipt: Receipt | None = None
    cursor: int | None = Field(default=None, ge=0, le=1024)
    checks: tuple[Check, ...] | None = None


def _private(path: Path) -> None:
    parent = path.parent.lstat()
    if (
        not stat.S_ISDIR(parent.st_mode)
        or parent.st_uid != os.getuid()
        or parent.st_mode & 0o077
    ):
        raise ValueError("A private operator directory is required")


async def _write(writer: asyncio.StreamWriter, message: _Message) -> None:
    writer.write(message.model_dump_json().encode() + b"\n")
    await writer.drain()


class LocalDriver:
    """One trusted operator connection per trial with no remote commands."""

    def __init__(self, socket: Path, tenant: str) -> None:
        self.socket = socket
        self.tenant = tenant
        self._channel: (
            tuple[asyncio.StreamReader, asyncio.StreamWriter] | None
        ) = None

    async def _exchange(self, request: _Request) -> _Reply:
        if self._channel is None:
            raise ValueError("Driver is disconnected")
        reader, writer = self._channel
        await _write(writer, request)
        reply = await self._receive(reader)
        closing = request.action == "close"
        if closing and not reply.closed:
            # One cancelled operation may still have a response in flight.
            reply = await self._receive(reader)
        if reply.closed != closing:
            raise ValueError("Invalid driver cleanup acknowledgement")
        return reply

    async def _receive(self, reader: asyncio.StreamReader) -> _Reply:
        data = await reader.readline()
        if not data:
            raise ValueError("Driver refused the operation")
        reply = _Reply.model_validate_json(data)
        if reply.tenant != self.tenant:
            raise ValueError("Driver tenant mismatch")
        return reply

    async def prepare(self, probe: Probe) -> None:
        """Bind the driver to its local probe before work starts."""
        _private(self.socket)
        metadata = self.socket.lstat()
        if (
            self._channel
            or not stat.S_ISSOCK(metadata.st_mode)
            or metadata.st_uid != os.getuid()
        ):
            raise ValueError("Invalid driver socket")
        self._channel = await asyncio.open_unix_connection(self.socket)
        try:
            await self._exchange(
                _Request(tenant=self.tenant, action="prepare", probe=probe)
            )
        except Exception:
            self._channel[1].close()
            self._channel = None
            raise

    async def submit(self, batch: int) -> Receipt:
        """Wait for one durable completion."""
        result = await self._exchange(
            _Request(tenant=self.tenant, action="submit", batch=batch)
        )
        if result.receipt is None:
            raise ValueError("Missing completion")
        return result.receipt

    async def _cursor(self, action: Literal["interrupt", "resume"]) -> int:
        result = await self._exchange(
            _Request(tenant=self.tenant, action=action)
        )
        if result.cursor is None:
            raise ValueError("Missing recovery evidence")
        return result.cursor

    async def interrupt(self) -> int:
        """Stop the worker and return its committed next offset."""
        return await self._cursor("interrupt")

    async def resume(self) -> int:
        """Restart the worker and return its restored offset."""
        return await self._cursor("resume")

    async def inspect(self, other_tenant: str) -> tuple[Check, ...]:
        """Obtain both directions of the boundary checks."""
        result = await self._exchange(
            _Request(tenant=self.tenant, action="inspect", other=other_tenant)
        )
        if result.checks is None:
            raise ValueError("Missing inspection")
        return result.checks

    async def close(self) -> None:
        """Await operator cleanup and close the connection."""
        if self._channel is None:
            return
        _, writer = self._channel
        try:
            await self._exchange(_Request(tenant=self.tenant, action="close"))
        finally:
            writer.close()
            self._channel = None
            await writer.wait_closed()


async def _operate(port: TenantPort, request: _Request) -> _Reply:
    tenant = port.tenant
    if request.action == "submit" and request.batch is not None:
        return _Reply(tenant=tenant, receipt=await port.submit(request.batch))
    if request.action == "interrupt":
        return _Reply(tenant=tenant, cursor=await port.interrupt())
    if request.action == "resume":
        return _Reply(tenant=tenant, cursor=await port.resume())
    if (
        request.action == "inspect"
        and request.other
        and request.other != tenant
    ):
        return _Reply(tenant=tenant, checks=await port.inspect(request.other))
    raise ValueError("Invalid driver action")


async def _session(
    port: TenantPort, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> None:
    prepared = False
    try:
        while data := await reader.readline():
            request = _Request.model_validate_json(data)
            if request.tenant != port.tenant:
                return
            if not prepared:
                if request.action != "prepare" or request.probe is None:
                    return
                prepared = True
                await port.prepare(request.probe)
                await _write(writer, _Reply(tenant=port.tenant))
            elif request.action == "close":
                break
            else:
                await _write(writer, await _operate(port, request))
        else:
            return
    finally:
        if prepared:
            async with asyncio.timeout(30):
                await port.close()
    await _write(writer, _Reply(tenant=port.tenant, closed=True))


async def serve(
    port: TenantPort, socket: Path, *, timeout_seconds: float = 120
) -> None:
    """Serve one trusted coordinator at a time until cancelled.

    The caller owns a fresh socket path under a private directory. The server
    terminates on unexpected operator failures to prevent reuse of dirty state.
    """
    _private(socket)
    if os.path.lexists(socket):
        raise ValueError("Refusing to replace an existing socket")
    async with asyncio.TaskGroup() as group:
        busy = False

        async def session(
            reader: asyncio.StreamReader, writer: asyncio.StreamWriter
        ) -> None:
            nonlocal busy
            try:
                async with asyncio.timeout(timeout_seconds):
                    await _session(port, reader, writer)
            finally:
                busy = False
                writer.close()
                await writer.wait_closed()

        def accept(
            reader: asyncio.StreamReader, writer: asyncio.StreamWriter
        ) -> None:
            nonlocal busy
            if busy:
                writer.close()
                return
            busy = True
            group.create_task(session(reader, writer))

        server = await asyncio.start_unix_server(accept, socket, backlog=1)
        async with server:
            await server.serve_forever()
