"""Rotate estimation physically while keeping one budget per replay selector."""

import os
import re
import select
import socket
import subprocess
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from time import perf_counter_ns
from typing import BinaryIO

from science.cooperation.isolation import (
    MAX_BYTES,
    Batch,
    Panel,
    validate_batch,
)

_LIMIT_NS = 300_000_000_000


def _freeze(panels: tuple[Panel, ...], selectors: tuple[str, ...]) -> bytes:
    if (
        not 1 <= len(selectors) <= 12
        or len(set(selectors)) != len(selectors)
        or any(not re.fullmatch("[a-zA-Z_]{1,32}", name) for name in selectors)
        or not 1 <= len(panels) <= 200
        or len({p.source for p in panels}) != len(panels)
        or len({p.projection is None for p in panels}) != 1
        or len(set(selectors) | {k for p in panels for k in p.scores}) > 64
    ):
        raise ValueError("Invalid selector wave")
    packet = b"".join(panel.wire + b"\n" for panel in panels)
    if len(packet) > MAX_BYTES:
        raise ValueError("Oversized selector input")
    return packet


@dataclass(frozen=True, slots=True)
class _Child:
    selector: str
    channel: socket.socket
    worker: subprocess.Popen[bytes]
    output: BinaryIO
    started: int

    def stop(self) -> None:
        if self.worker.poll() is None:
            try:
                self.worker.kill()
            finally:
                self.worker.wait()

    def remaining(self) -> float:
        available = self.started + _LIMIT_NS - perf_counter_ns()
        if available <= 0:
            raise subprocess.TimeoutExpired(self.selector, _LIMIT_NS / 1e9)
        return available / 1e9

    def step(self, earliest: "_Child") -> None:
        # The first child remains live throughout the panel loop. Its
        # deadline bounds every sibling's turn, including socket waits.
        pending = select.poll()
        pending.register(self.channel, select.POLLIN)
        if pending.poll(0):
            raise ValueError("Premature reply or closed selector channel")
        try:
            self.channel.settimeout(earliest.remaining())
            self.channel.sendall(b"G")
            self.channel.settimeout(earliest.remaining())
            if self.channel.recv(2) != b"K":
                raise ValueError("Missing or malformed fit acknowledgement")
        except TimeoutError as error:
            raise subprocess.TimeoutExpired(
                self.selector, _LIMIT_NS / 1e9
            ) from error

    def finish(self) -> tuple[bytes, int]:
        code = self.worker.wait(timeout=self.remaining())
        wall = perf_counter_ns() - self.started
        if code:
            raise subprocess.CalledProcessError(code, self.selector)
        self.channel.settimeout(self.remaining())
        if self.channel.recv(1):
            raise ValueError("Unexpected trailing fit acknowledgement")
        self.output.seek(0)
        return self.output.read(65537), wall


def _start(stack: ExitStack, selector: str, packet: bytes) -> _Child:
    home = stack.enter_context(
        TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR"))
    )
    output = stack.enter_context(TemporaryFile(dir=home))
    binary = Path.cwd() / "benchmarks/science/cooperation/isolated_fit"
    with TemporaryFile(dir=home) as source:
        source.write(packet)
        source.seek(0)
        parent, child = socket.socketpair()
        with child:
            stack.enter_context(parent)
            descriptor = child.fileno()
            started = perf_counter_ns()
            worker = subprocess.Popen(
                [str(binary), selector, str(descriptor)],
                pass_fds=(descriptor,),
                stdin=source,
                stdout=output,
                env={
                    "PATH": "/usr/bin:/bin",
                    "LC_ALL": "C.UTF-8",
                    "HOME": home,
                    "TMPDIR": home,
                    "TEST_TMPDIR": home,
                    "OPENBLAS_NUM_THREADS": "1",
                    "OMP_NUM_THREADS": "1",
                    "MKL_NUM_THREADS": "1",
                    "NUMEXPR_NUM_THREADS": "1",
                    "BLIS_NUM_THREADS": "1",
                },
            )
            peer = _Child(selector, parent, worker, output, started)
            stack.callback(peer.stop)
            return peer


def rotating(
    panels: tuple[Panel, ...],
    selectors: tuple[str, ...],
    *,
    record: Callable[[int, str], None] | None = None,
) -> dict[str, Batch]:
    """Run a bounded wave in cyclic order with one handshake per result.

    Each private child receives the same frozen stdin at offset zero. The
    callback runs immediately after each acknowledgement. An acknowledged
    prefix is only a trace until all exits and replies have been validated.

    Raises:
        ValueError: Invalid wave, framing, acknowledgement or result.
        OSError: Launch, private scratch space or socket failure.
        subprocess.SubprocessError: An exit or wall budget invalidated the wave.
    """
    packet = _freeze(panels, selectors)
    digest = sha256(packet).hexdigest()
    with ExitStack() as stack:
        children = tuple(_start(stack, name, packet) for name in selectors)
        for index in range(len(panels)):
            offset = index % len(children)
            for child in children[offset:] + children[:offset]:
                child.step(children[0])
                if record is not None:
                    record(index, child.selector)
        completed = {child.selector: child.finish() for child in children}
    return {
        name: validate_batch(panels, name, digest, raw, wall)
        for name, (raw, wall) in completed.items()
    }
