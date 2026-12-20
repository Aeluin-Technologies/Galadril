"""Real Linux engine, filesystem/network attacks, cancellation, and watchdog."""

import concurrent.futures
import json
import mmap
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import TypedDict

from native_measurement import measure
from native_startup import inherited_attributes
from worker_fixture import offline_bundle

MANIFEST = Path(sys.argv.pop(1)).resolve()
ENGINE = Path(sys.argv.pop(1)).resolve()
PROBE = Path(sys.argv.pop(1)).resolve()
SUPERVISOR = Path(sys.argv.pop(1)).resolve()
NATIVE = Path(sys.argv.pop(1)).resolve().parent
DIAGNOSTIC = Path(sys.argv.pop(1)).resolve()
CONTROLLER_UID = os.getuid()
WORKER_UID = 1000


class WorkerCredentials(TypedDict, total=False):
    user: int
    group: int
    extra_groups: tuple[int, ...]


def worker_credentials() -> WorkerCredentials:
    """Drops privileges only in the child so Bazel can write coverage."""
    if CONTROLLER_UID == 0:
        return {"user": WORKER_UID, "group": WORKER_UID, "extra_groups": ()}
    return {}


def own_worker_path(path: Path) -> None:
    """Makes test-owned paths accessible after the child changes identity."""
    if CONTROLLER_UID == 0:
        os.chown(path, WORKER_UID, WORKER_UID)


def rendered(source: bytes) -> bytes:
    return json.dumps({"entrypoint": list(source), "assets": []}).encode()


def receive(connection: socket.socket, count: int) -> bytes:
    result = bytearray()
    while len(result) < count:
        piece = connection.recv(count - len(result))
        if not piece:
            break
        result.extend(piece)
    return bytes(result)


class WorkerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # Stage the native runtime on Bazel's test volume, with a short
        # directory name for the supervisor's Unix socket.
        cls.directory = tempfile.TemporaryDirectory(
            prefix="doc-", dir=os.environ.get("TEST_TMPDIR", "/tmp")
        )
        cls.root = Path(cls.directory.name)
        cls.runtime = cls.root / "runtime"
        cls.runtime.mkdir()
        for directory in ("usr/lib", "lib"):
            source = NATIVE / directory
            if source.exists():
                shutil.copytree(source, cls.runtime / directory)
        shutil.copy2(ENGINE, cls.runtime / "compiler-worker")
        offline_bundle(MANIFEST, cls.runtime / "bundle.ttb")
        cls.probe_runtime = cls.root / "probe"
        shutil.copytree(cls.runtime, cls.probe_runtime, copy_function=os.link)
        (cls.probe_runtime / "compiler-worker").unlink()
        shutil.copy2(PROBE, cls.probe_runtime / "compiler-worker")
        cls.diagnostic = cls.root / "engine-diagnostic"
        shutil.copy2(DIAGNOSTIC, cls.diagnostic)
        cls.supervisor = cls.root / "supervision-harness"
        shutil.copy2(SUPERVISOR, cls.supervisor)
        (cls.root / "private.cls").write_text("synthetic other-job secret")
        # Match the deployed unprivileged identity after preparing public fixtures.
        if CONTROLLER_UID not in (0, WORKER_UID):
            raise RuntimeError("Native integration tests require UID 1000")
        if CONTROLLER_UID == 0:
            for path in (cls.root, *cls.root.rglob("*")):
                own_worker_path(path)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.directory.cleanup()

    def environment(self, runtime: Path, workspace: Path) -> dict[str, str]:
        own_worker_path(workspace)
        return {
            "PATH": "/",
            "LANG": "C.UTF-8",
            "DOCUMENT_COMPILER_WORKER_ROOTFS": str(runtime),
            "DOCUMENT_COMPILER_WORKSPACE": str(workspace),
            "DOCUMENT_COMPILER_PARENT_PID": str(os.getpid()),
            "TMPDIR": str(workspace),
            "HOME": str(workspace),
            "LD_LIBRARY_PATH": f"{runtime}/usr/lib/x86_64-linux-gnu:{runtime}/lib/x86_64-linux-gnu",
        }

    def test_isolated_executables_exclude_the_llvm_profile_writer(self) -> None:
        for executable in (ENGINE, PROBE, DIAGNOSTIC):
            with self.subTest(executable=executable.name):
                with (
                    executable.open("rb") as stream,
                    mmap.mmap(
                        stream.fileno(), 0, access=mmap.ACCESS_READ
                    ) as content,
                ):
                    self.assertEqual(
                        content.find(b"__llvm_profile_write_file"),
                        -1,
                        "Coverage writers cannot run inside the worker policy",
                    )

    def test_worker_credentials_do_not_change_coverage_writer_identity(
        self,
    ) -> None:
        """Bazel writes Python coverage after the native test suite exits."""
        self.assertEqual(os.getuid(), CONTROLLER_UID)

    @unittest.skipUnless(CONTROLLER_UID == 0, "Requires changing child groups")
    def test_unrelated_supplementary_group_prevents_startup(self) -> None:
        """A valid job cannot inherit the launcher's unrelated group."""
        credentials = worker_credentials()
        credentials["extra_groups"] = (65534,)
        with tempfile.TemporaryDirectory(dir=self.root) as workspace:
            result = subprocess.run(
                [str(self.runtime / "compiler-worker")],
                env=self.environment(self.runtime, Path(workspace)),
                input=rendered(
                    rb"\documentclass{article}\begin{document}Denied\end{document}"
                ),
                capture_output=True,
                timeout=70,
                check=False,
                **credentials,
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(result.stdout)

    def test_real_latex_class_and_macro_produce_pdf(self) -> None:
        measure("compiler", self.compile_letter)

    def compile_letter(self) -> None:
        with tempfile.TemporaryDirectory(dir=self.root) as workspace:
            project = {
                "entrypoint": list(
                    rb"\documentclass{letter}\begin{document}\reference{Test} Hello\end{document}"
                ),
                "assets": [
                    {
                        "path": "letter.cls",
                        "data": list(
                            rb"\NeedsTeXFormat{LaTeX2e}\ProvidesClass{letter}\LoadClass{article}\newcommand{\reference}[1]{\textbf{#1}}"
                        ),
                    }
                ],
            }
            result = subprocess.run(
                [str(self.runtime / "compiler-worker")],
                env=self.environment(self.runtime, Path(workspace)),
                input=json.dumps(project).encode(),
                capture_output=True,
                timeout=70,
                check=False,
                **worker_credentials(),
            )
            diagnostic = b""
            if result.returncode != 0:
                with tempfile.TemporaryDirectory(
                    dir=self.root
                ) as diagnostic_workspace:
                    detail = subprocess.run(
                        [str(self.diagnostic)],
                        env=self.environment(
                            self.runtime, Path(diagnostic_workspace)
                        ),
                        input=json.dumps(project).encode(),
                        capture_output=True,
                        timeout=70,
                        check=False,
                        **worker_credentials(),
                    )
                    diagnostic = detail.stderr + detail.stdout[-4096:]
            self.assertEqual(
                result.returncode,
                0,
                (result.stderr + diagnostic).decode(errors="replace"),
            )
            self.assertTrue(result.stdout.startswith(b"%PDF-"))

    def test_concurrent_compilations_are_isolated_and_repeatable(self) -> None:
        def compile_one(_: int) -> bytes:
            with tempfile.TemporaryDirectory(dir=self.root) as workspace:
                result = subprocess.run(
                    [str(self.runtime / "compiler-worker")],
                    env=self.environment(self.runtime, Path(workspace)),
                    input=rendered(
                        rb"\documentclass{article}\begin{document}Repeatable\end{document}"
                    ),
                    capture_output=True,
                    timeout=70,
                    check=False,
                    **worker_credentials(),
                )
                self.assertEqual(
                    result.returncode, 0, result.stderr.decode(errors="replace")
                )
                self.assertTrue(result.stdout.startswith(b"%PDF-"))
                return result.stdout

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            outputs = tuple(executor.map(compile_one, range(2)))
        self.assertEqual(outputs[0], outputs[1])

    def test_latex_failure_does_not_emit_a_partial_pdf(self) -> None:
        with tempfile.TemporaryDirectory(dir=self.root) as workspace:
            result = subprocess.run(
                [str(self.runtime / "compiler-worker")],
                env=self.environment(self.runtime, Path(workspace)),
                input=rendered(
                    rb"\documentclass{article}\begin{document}Hello\UndefinedFixtureCommand\end{document}"
                ),
                capture_output=True,
                timeout=70,
                check=False,
                **worker_credentials(),
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")

    def test_landlock_denies_other_jobs_and_runtime_writes(self) -> None:
        with tempfile.TemporaryDirectory(dir=self.root) as workspace:
            result = subprocess.run(
                [str(self.probe_runtime / "compiler-worker")],
                env=self.environment(self.probe_runtime, Path(workspace)),
                input=rendered(b"filesystem"),
                capture_output=True,
                timeout=10,
                check=False,
                **worker_credentials(),
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            self.assertTrue(result.stdout.startswith(b"%PDF-"))

    def test_trusted_startup_rejects_regular_file_as_stdin(self) -> None:
        with (
            tempfile.TemporaryDirectory(dir=self.root) as workspace,
            tempfile.TemporaryFile() as source,
        ):
            source.write(rendered(b"filesystem"))
            source.seek(0)
            result = subprocess.run(
                [str(self.probe_runtime / "compiler-worker")],
                env=self.environment(self.probe_runtime, Path(workspace)),
                stdin=source,
                capture_output=True,
                timeout=10,
                check=False,
                **worker_credentials(),
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(result.stdout)

    def test_mandatory_setup_precedes_project_decode(self) -> None:
        worker = str(self.probe_runtime / "compiler-worker")
        for mode, allowed, command in inherited_attributes([worker]):
            with (
                self.subTest(mode=mode),
                tempfile.TemporaryDirectory(dir=self.root) as workspace,
            ):
                result = subprocess.run(
                    command,
                    env=self.environment(self.probe_runtime, Path(workspace)),
                    input=rendered(b"filesystem"),
                    capture_output=True,
                    check=False,
                    timeout=10,
                    **worker_credentials(),
                )
                self.assertEqual(result.returncode == 0, allowed, result.stderr)
                self.assertEqual(result.stdout.startswith(b"%PDF-"), allowed)

    def test_network_syscall_kills_the_process(self) -> None:
        with tempfile.TemporaryDirectory(dir=self.root) as workspace:
            result = subprocess.run(
                [str(self.probe_runtime / "compiler-worker")],
                env=self.environment(self.probe_runtime, Path(workspace)),
                input=rendered(b"network"),
                capture_output=True,
                timeout=10,
                check=False,
                **worker_credentials(),
            )
            self.assertEqual(
                result.returncode, -signal.SIGSYS, result.stderr.decode()
            )

    def start_supervisor(self, state: Path) -> subprocess.Popen[bytes]:
        state.mkdir()
        own_worker_path(state)
        for name in ("private.cls", "queue.db", "storage-secret"):
            fixture = state / name
            fixture.write_text("synthetic service or other-job secret")
            own_worker_path(fixture)
        environment = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(state),
            "DOCUMENT_COMPILER_WORKER_ROOTFS": str(self.probe_runtime),
            "DOCUMENT_COMPILER_WORKER_STATE": str(state),
            "DOCUMENT_COMPILER_WORKER_SOCKET": str(state / "worker.sock"),
            "OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:9",
            "OTEL_EXPORTER_OTLP_TIMEOUT": "1000",
            "AWS_SECRET_ACCESS_KEY": "synthetic-credential-not-for-child",
            "DOCUMENT_COMPILER_S3_ACCESS_KEY": "synthetic-access-key",
            "DOCUMENT_COMPILER_S3_SECRET_KEY": "synthetic-storage-secret",
            "DOCUMENT_COMPILER_QUEUE_PATH": str(state / "queue.db"),
        }
        process = subprocess.Popen(
            [str(self.supervisor)],
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            **worker_credentials(),
        )
        deadline = time.monotonic() + 10
        while not (state / "worker.sock").exists():
            if process.poll() is not None:
                self.fail(process.communicate(timeout=3)[1].decode())
            if time.monotonic() > deadline:
                process.kill()
                self.fail(process.communicate(timeout=3)[1].decode())
            time.sleep(0.02)
        return process

    def connect(self, state: Path, source: bytes) -> socket.socket:
        connection = socket.socket(socket.AF_UNIX)
        connection.settimeout(70)
        connection.connect(str(state / "worker.sock"))
        payload = rendered(source)
        connection.sendall(struct.pack(">I", len(payload)) + payload)
        return connection

    def stop(self, process: subprocess.Popen[bytes]) -> None:
        if process.poll() is None:
            process.terminate()
        try:
            process.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate(timeout=3)
            self.fail("Supervisor did not terminate")

    def wait_for_pid(self, state: Path) -> int:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            for path in state.glob("*/pid"):
                return int(path.read_text())
            time.sleep(0.01)
        self.fail("Worker did not start")

    def test_supervisor_prunes_credentials_and_cancels_a_blocked_child(
        self,
    ) -> None:
        state = self.root / "cancellation"
        process = self.start_supervisor(state)
        try:
            with self.connect(state, b"filesystem") as connection:
                size = struct.unpack(">I", receive(connection, 4))[0]
                self.assertTrue(receive(connection, size).startswith(b"%PDF-"))
            connection = self.connect(state, b"sleep")
            pid = self.wait_for_pid(state)
            connection.close()
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    if not any(state.glob("job-*")):
                        break
                time.sleep(0.02)
            else:
                self.fail("Cancelled worker or its workspace remained")
        finally:
            self.stop(process)

    def test_shared_supervisor_keeps_concurrent_jobs_isolated(self) -> None:
        state = self.root / "shared-supervisor"
        process = self.start_supervisor(state)

        def compile_one() -> bytes:
            with self.connect(state, b"filesystem") as connection:
                size = struct.unpack(">I", receive(connection, 4))[0]
                return receive(connection, size)

        try:
            with concurrent.futures.ThreadPoolExecutor(
                max_workers=2
            ) as executor:
                first = executor.submit(compile_one)
                second = executor.submit(compile_one)
                self.assertEqual(first.result(), second.result())
                self.assertTrue(first.result().startswith(b"%PDF-"))
        finally:
            self.stop(process)

    def test_wall_watchdog_kills_a_sleeping_child(self) -> None:
        state = self.root / "watchdog"
        process = self.start_supervisor(state)
        try:
            started = time.monotonic()
            with self.connect(state, b"sleep") as connection:
                pid = self.wait_for_pid(state)
                self.assertEqual(receive(connection, 4), b"")
            elapsed = time.monotonic() - started
            self.assertGreaterEqual(elapsed, 55)
            self.assertLess(elapsed, 68)
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)
        finally:
            self.stop(process)


if __name__ == "__main__":
    unittest.main()
