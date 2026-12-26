"""One disposable Seatbelt process per trusted matched-study worker."""

import hashlib
import math
import os
import resource
import select
import signal
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path
from typing import Protocol

_MAX_LINE = 80 << 20


class IsolationError(RuntimeError):
    """Stop the study without disclosing paths or worker output."""


class WorkerRefused(RuntimeError):
    """Authenticated worker explicitly declined the requested representation."""


class Meter(Protocol):
    """Controller-owned ledger spanning all phases, including failed launches."""

    scratch: Path

    @property
    def deadline(self) -> float: ...
    def watch(self, pid: int) -> None: ...
    def reap(self, pid: int, usage: resource.struct_rusage) -> None: ...
    def check(self) -> None: ...


def _validate(path: Path) -> Path:
    if path.resolve(strict=True) != path:
        raise IsolationError("redirected path")
    return path


def _pin(path: Path, expected: str) -> None:
    if not _validate(path).is_file() or path.stat().st_nlink != 1:
        raise IsolationError("ambiguous executable")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise IsolationError("worker identity mismatch")


def _private(path: Path) -> None:
    info = _validate(path).stat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        raise IsolationError("private directory required")


@dataclass(frozen=True)
class PythonRuntime:
    """Trusted, separately authenticated runtime trees and literal model files.

    Import roots affect lookup only. They never confer read authority.
    """

    executable: Path
    executable_sha256: str
    imports: tuple[Path, ...]
    libraries: tuple[Path, ...]
    assets: tuple[Path, ...] = ()


def _command(
    worker: Path,
    runtime: PythonRuntime | None,
    scratch: Path,
    writable: bool,
    controls: tuple[Path, ...],
) -> list[str]:
    executable = runtime.executable if runtime else worker
    rules = [
        "(version 1)",
        "(deny default (with no-log))",
        "(deny process-info* file-map-executable nvram* (with no-log))",
        '(allow file-read-data (literal "/"))',
        '(allow sysctl-read (sysctl-name "hw.pagesize_compat"))',
        '(allow process-exec (literal (param "EXEC")))',
        '(allow file-read* file-map-executable (literal (param "EXEC")))',
        '(allow file-read* (literal (param "WORKER")))',
    ]
    params = {"EXEC": executable, "WORKER": worker, "SCRATCH": scratch}
    if writable:
        rules.append(
            '(allow file-read* file-write* (subpath (param "SCRATCH")))'
        )
        rules.append("(deny file-write-create (vnode-type SYMLINK))")
    argv = [str(executable)]
    if runtime:
        rules.append(
            '(allow sysctl-read (sysctl-name "kern.ostype") (sysctl-name "kern.osrelease") (sysctl-name "kern.version") (sysctl-name "hw.machine") (sysctl-name "kern.hostname"))'
        )
        rules.append('(allow file-read-data (literal "/dev/urandom"))')
        rules.append(
            '(allow file-read-metadata file-read-data (literal (param "SCRATCH")))'
        )
        rules.append('(allow file-write-data (literal "/dev/null"))')
        _pin(executable, runtime.executable_sha256)
        for i, path in enumerate((*runtime.libraries, *runtime.assets)):
            _validate(path)
            if path in runtime.assets and not path.is_file():
                raise IsolationError("expected literal asset")
            if any(
                p.is_relative_to(path) or path.is_relative_to(p.parent)
                for p in (*controls, scratch)
            ):
                raise IsolationError("overlapping read grant")
            key = f"READ{i}"
            params[key] = path
            selector = "subpath" if path.is_dir() else "literal"
            operations = (
                "file-read*"
                if path in runtime.assets
                else "file-read* file-map-executable"
            )
            rules.append(f'(allow {operations} ({selector} (param "{key}")))')
        parents = sorted(
            {parent for asset in runtime.assets for parent in asset.parents}
        )
        for i, parent in enumerate(parents):
            if parent in {p.parent for p in controls}:
                raise IsolationError("overlapping parent")
            params[f"PARENT{i}"] = parent
            rules.append(
                f'(allow file-read-metadata (literal (param "PARENT{i}")))'
            )
        bootstrap = (
            "import sys,runpy;"
            f"sys.path.extend({[str(_validate(p)) for p in runtime.imports]!r});"
            "sys.argv.pop(0);runpy.run_path(sys.argv[0],run_name='__main__')"
        )
        argv.extend(("-I", "-S", "-B", "-u", "-c", bootstrap, str(worker)))
    command = [
        "/bin/sh",
        "-c",
        'ulimit -c 0 && exec /usr/bin/sandbox-exec "$@"',
        "launcher",
    ]
    for key, path in params.items():
        command.extend(("-D", f"{key}={path}"))
    return [*command, "-p", "\n".join(rules), *argv, *map(str, controls)]


class _Phase(Enum):
    LAUNCHED = auto()
    ADMITTED = auto()
    INGESTING = auto()
    SEALED = auto()
    QUERY_SENT = auto()
    FINISHED = auto()


class Channel:
    """Bounded single-reader duplex pipe. Only the trusted scheduler sends queries."""

    def __init__(
        self, process: subprocess.Popen[bytes], meter: Meter, deadline: float
    ) -> None:
        self.process = process
        self.meter = meter
        self.deadline = deadline
        self.pending = bytearray()
        self.phase = _Phase.LAUNCHED
        if process.stdin is None or process.stdout is None:
            raise IsolationError("missing pipes")
        self.writer = process.stdin
        self.reader = process.stdout
        os.set_blocking(self.writer.fileno(), False)
        os.set_blocking(self.reader.fileno(), False)

    def _remaining(self) -> float:
        self.meter.check()
        remaining = min(self.deadline, self.meter.deadline) - time.monotonic()
        if not math.isfinite(remaining) or remaining <= 0:
            raise TimeoutError
        return min(remaining, 0.05)

    def admit(self) -> None:
        """Require one initial denial acknowledgment before any data."""
        if self.phase != _Phase.LAUNCHED or self._frame(6) != b"DENIED":
            raise IsolationError("missing denial acknowledgment")
        self.phase = _Phase.ADMITTED

    def send(self, data: bytes) -> None:
        """Write one approved frame within the cumulative deadline."""
        if not data or len(data) > _MAX_LINE:
            raise IsolationError("invalid input length")
        if self.phase == _Phase.ADMITTED:
            self.phase = _Phase.INGESTING
        elif self.phase == _Phase.SEALED:
            self.phase = _Phase.QUERY_SENT
        else:
            raise IsolationError("unexpected worker input phase")
        view = memoryview(data)
        while view:
            if select.select([], [self.writer], [], self._remaining())[1]:
                view = view[os.write(self.writer.fileno(), view) :]

    def _read(self, size: int) -> bytes:
        while not select.select([self.reader], [], [], self._remaining())[0]:
            pass
        return os.read(self.reader.fileno(), min(size, 65536))

    def read_line(self, limit: int) -> bytes:
        """Read a bounded private frame without the LF delimiter."""
        if self.phase != _Phase.INGESTING:
            raise IsolationError("unexpected feature frame")
        frame = self._frame(limit)
        if frame == b"REFUSED":
            raise WorkerRefused
        if frame in {b"DENIED", b"SEALED"}:
            raise IsolationError("unexpected control frame")
        return frame

    def _frame(self, limit: int) -> bytes:
        if not 0 < limit <= _MAX_LINE:
            raise IsolationError("invalid output bound")
        start = 0
        while (end := self.pending.find(b"\n", start)) < 0:
            start = len(self.pending)
            if start > limit or not (block := self._read(limit + 1 - start)):
                raise IsolationError("incomplete or overlong frame")
            self.pending.extend(block)
        if end > limit:
            raise IsolationError("overlong frame")
        frame = bytes(self.pending[:end])
        del self.pending[: end + 1]
        return frame

    def seal(self) -> None:
        """Require exactly one document seal before the query."""
        if self.phase != _Phase.INGESTING:
            raise IsolationError("unexpected document seal")
        response = self._frame(7)
        if response == b"REFUSED":
            raise WorkerRefused
        if response != b"SEALED":
            raise IsolationError("invalid document seal")
        self.phase = _Phase.SEALED

    def finish(self, limit: int) -> bytes:
        """Close input, require one final response, EOF and successful termination."""
        if self.phase != _Phase.QUERY_SENT:
            raise IsolationError("missing query")
        self.phase = _Phase.FINISHED
        self.writer.close()
        response = self._frame(limit)
        if response in {b"DENIED", b"SEALED"} or self.pending or self._read(1):
            raise IsolationError("unexpected worker output")
        while not _reap(self.process, self.meter, False):
            time.sleep(min(0.001, self._remaining()))
        if self.process.returncode:
            raise IsolationError("worker failed")
        return response


def _reap(process: subprocess.Popen[bytes], meter: Meter, block: bool) -> bool:
    pid, status, usage = os.wait4(process.pid, 0 if block else os.WNOHANG)
    if pid:
        process.returncode = os.waitstatus_to_exitcode(status)
        meter.reap(pid, usage)
    return bool(pid)


def _close(process: subprocess.Popen[bytes], meter: Meter) -> None:
    """Kill unfinished work and account for its resources exactly once."""
    try:
        if process.returncode is None:
            try:
                os.kill(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            _reap(process, meter, True)
    finally:
        if process.stdout:
            process.stdout.close()
        if process.stdin:
            process.stdin.close()


@dataclass(frozen=True)
class Sandbox:
    """One pinned worker. Only fixed, reviewed launch arguments are permitted."""

    worker: Path
    sha256: str
    args: tuple[str, ...] = ()
    python: PythonRuntime | None = None
    writable: bool = False

    @contextmanager
    def open(
        self,
        source: Path,
        meter: Meter,
        deadline: float,
        *,
        source_identity: tuple[int, int] | None = None,
    ) -> Generator[Channel]:
        """Require permission denial for all three existing controls before handoff."""
        if (
            sys.platform != "darwin"
            or not math.isfinite(deadline)
            or deadline <= time.monotonic()
        ):
            raise IsolationError("unavailable confinement")
        _pin(self.worker, self.sha256)
        _private(source.parent)
        _private(meter.scratch)
        info = _validate(source).stat()
        if (
            source.name != "source"
            or not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_nlink != (2 if source_identity else 1)
            or (
                source_identity is not None
                and (info.st_dev, info.st_ino) != source_identity
            )
        ):
            raise IsolationError("invalid neutral source")
        with tempfile.TemporaryDirectory(dir=meter.scratch) as root:
            scratch = Path(root) / "work"
            scratch.mkdir(mode=0o700)
            controls = (source, Path(root) / "grader", Path(root) / "sibling")
            for path in controls[1:]:
                path.touch(mode=0o600, exist_ok=False)
            command = _command(
                self.worker, self.python, scratch, self.writable, controls
            )
            env: dict[str, str] = dict.fromkeys(
                ("HOME", "TMPDIR", "XDG_CACHE_HOME", "MPLCONFIGDIR"),
                str(scratch),
            )
            env.update(
                LANG="C",
                OPENBLAS_NUM_THREADS="1",
                OMP_NUM_THREADS="1",
                VECLIB_MAXIMUM_THREADS="1",
            )
            meter.check()
            process = subprocess.Popen(
                [*command, *self.args],
                cwd=scratch,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                start_new_session=True,
                umask=0o077,
            )
            try:
                meter.watch(process.pid)
                channel = Channel(process, meter, deadline)
                channel.admit()
                if not os.path.samestat(info, source.lstat()):
                    raise IsolationError("source changed")
                yield channel
            finally:
                _close(process, meter)
