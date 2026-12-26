"""Synthetic isolation and two-phase protocol tests. No dataset access."""

import hashlib
import os
import resource
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path

from supervisor import IsolationError, PythonRuntime, Sandbox, WorkerRefused


class Meter:
    """Track process supervision for synthetic tests."""

    def __init__(self, path: Path) -> None:
        self.scratch = path
        self.deadline = time.monotonic() + 10
        self.active: set[int] = set()

    def watch(self, pid: int) -> None:
        self.active.add(pid)

    def reap(self, pid: int, usage: resource.struct_rusage) -> None:
        self.active.remove(pid)

    def check(self) -> None:
        if time.monotonic() >= self.deadline:
            raise TimeoutError


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@unittest.skipUnless(sys.platform == "darwin", "requires Seatbelt")
class Isolation(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(dir="/private/tmp")
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.source = root / "source"
        self.source.write_bytes(b"synthetic")
        self.source.chmod(0o600)
        self.meter = Meter(root / "scratch")
        self.meter.scratch.mkdir(mode=0o700)
        executable = Path(sys.executable).resolve()
        self.runtime = PythonRuntime(
            executable,
            digest(executable),
            (),
            (executable.parent.parent / "lib",),
        )
        self.worker = root / "worker.py"

    def test_denials_before_documents(self) -> None:
        self.worker.write_text("""
import ctypes, errno, os, resource, socket, sys
from pathlib import Path
assert resource.getrlimit(resource.RLIMIT_CORE) == (0, 0)
assert 'INJECTED' not in os.environ
assert len(sys.argv) == 4
for fd in range(3, 512):
    try:
        os.fstat(fd)
    except OSError:
        continue
    raise AssertionError
def denied(action):
    try:
        action()
    except PermissionError:
        return
    raise AssertionError
for name in sys.argv[1:]:
    p = Path(name)
    denied(p.read_bytes)
    denied(p.stat)
    denied(lambda: list(p.parent.iterdir()))
denied(lambda: socket.create_connection(('127.0.0.1', 1)))
denied(lambda: socket.socket(socket.AF_UNIX).connect(sys.argv[1] + '.sock'))
proc = ctypes.CDLL(None, use_errno=True)
buffer = ctypes.create_string_buffer(4096)
length = proc.proc_pidpath(os.getppid(), buffer, 4096)
assert length <= 0, (length, ctypes.get_errno())
assert ctypes.get_errno() in (errno.EPERM, errno.EACCES)
denied(lambda: os.symlink(sys.argv[1], 'link'))
denied(lambda: os.link(sys.argv[1], 'copy'))
denied(lambda: os.kill(os.getppid(), 0))
denied(lambda: os.spawnv(os.P_WAIT, '/usr/bin/true', ['/usr/bin/true']))
denied(lambda: Path('../outside').write_text('denied'))
Path('inside').write_text('ok')
assert Path('inside').read_text() == 'ok'
print('DENIED')
assert input() == 'document'
print('SEALED')
assert input() == 'question'
assert not sys.stdin.read()
print('0')
""")
        runner = Sandbox(
            self.worker, digest(self.worker), python=self.runtime, writable=True
        )
        listener = socket.socket(socket.AF_UNIX)
        self.addCleanup(listener.close)
        listener.bind(str(self.source) + ".sock")
        listener.listen()
        with self.source.open("rb") as stream:
            os.set_inheritable(stream.fileno(), True)
            os.environ["INJECTED"] = "synthetic"
            self.addCleanup(os.environ.pop, "INJECTED")
            with runner.open(
                self.source, self.meter, self.meter.deadline
            ) as channel:
                channel.send(b"document\n")
                channel.seal()
                channel.send(b"question\n")
                self.assertEqual(channel.finish(1), b"0")
        self.assertFalse(self.meter.active)
        self.assertEqual(list(self.meter.scratch.iterdir()), [])

    def test_bad_acknowledgment(self) -> None:
        self.worker.write_text("print('SEALED')")
        with self.assertRaises(IsolationError):
            runner = Sandbox(
                self.worker, digest(self.worker), python=self.runtime
            )
            with runner.open(self.source, self.meter, self.meter.deadline):
                self.fail("admitted without denial")
        self.assertFalse(self.meter.active)

    def test_self_reexecution_still_sandboxed(self) -> None:
        self.worker.write_text("""
import os, sys
if len(sys.argv) == 4:
    os.execv(sys.executable, [sys.executable, '-I', '-S', '-B', '-u', *sys.argv, 'again'])
try:
    open(sys.argv[1], 'rb')
except PermissionError:
    print('DENIED')
    assert input() == 'document'
    print('SEALED')
    print('0')
""")
        runner = Sandbox(self.worker, digest(self.worker), python=self.runtime)
        with runner.open(
            self.source, self.meter, self.meter.deadline
        ) as channel:
            channel.send(b"document\n")
            channel.seal()
            self.assertEqual(channel.finish(1), b"0")

    def test_reject_restarts_and_extra_responses(self) -> None:
        for response in ("DENIED", "SEALED", "01", "0\n1", ""):
            with self.subTest(response=response):
                self.worker.write_text(
                    f"print('DENIED');input();print('SEALED');input();print({response!r})"
                )
                runner = Sandbox(
                    self.worker, digest(self.worker), python=self.runtime
                )
                with runner.open(
                    self.source, self.meter, self.meter.deadline
                ) as channel:
                    channel.send(b"doc\n")
                    channel.seal()
                    channel.send(b"query\n")
                    if not response:
                        self.assertEqual(channel.finish(1), b"")
                    else:
                        with self.assertRaises(IsolationError):
                            channel.finish(1)
                self.assertFalse(self.meter.active)

    def test_timeout_reaps_worker(self) -> None:
        self.worker.write_text("import time; print('DENIED'); time.sleep(10)")
        runner = Sandbox(self.worker, digest(self.worker), python=self.runtime)
        with self.assertRaises(TimeoutError):
            with runner.open(
                self.source, self.meter, self.meter.deadline
            ) as channel:
                self.meter.deadline = time.monotonic() + 0.05
                channel.seal()
        self.assertFalse(self.meter.active)
        self.assertEqual(list(self.meter.scratch.iterdir()), [])

    def test_explicit_worker_refusal(self) -> None:
        self.worker.write_text("print('DENIED');input();print('REFUSED')")
        runner = Sandbox(self.worker, digest(self.worker), python=self.runtime)
        with self.assertRaises(WorkerRefused):
            with runner.open(
                self.source, self.meter, self.meter.deadline
            ) as channel:
                channel.send(b"document\n")
                channel.seal()
        self.assertFalse(self.meter.active)
