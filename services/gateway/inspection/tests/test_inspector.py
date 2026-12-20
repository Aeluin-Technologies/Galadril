"""Exercise the actual production child under Linux syscall confinement."""

import os
import select
import subprocess
import sys
import tempfile
import unittest

from native_measurement import measure
from unprivileged_supervisor import drop_supervisor_privileges


class IsolatedInspector(unittest.TestCase):
    def test_closes_inherited_pipe_before_request(self) -> None:
        reader, writer = os.pipe()
        try:
            with subprocess.Popen(
                [
                    "services/gateway/inspection/upload-inspector",
                    str(os.getpid()),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env={},
                pass_fds=(writer,),
            ) as child:
                os.close(writer)
                ready, _, _ = select.select([reader], [], [], 2)
                self.assertTrue(ready, "worker retained an inherited writer")
                self.assertEqual(os.read(reader, 1), b"")
                self.assertIsNone(child.poll())
                self.assertEqual(
                    child.communicate(b"text/plain\0ok", timeout=5), (b"", b"")
                )
                self.assertEqual(child.returncode, 0)
        finally:
            os.close(reader)

    def test_regular_file_cannot_replace_the_protocol_pipe(self) -> None:
        with tempfile.TemporaryFile() as source:
            source.write(b"text/plain\0ok")
            source.seek(0)
            result = subprocess.run(
                [
                    "services/gateway/inspection/upload-inspector",
                    str(os.getpid()),
                ],
                env={},
                stdin=source,
                capture_output=True,
                timeout=5,
                check=False,
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(result.stdout or result.stderr)

    def test_untrusted_parent_and_partial_install_never_read(self) -> None:
        binary = "services/gateway/inspection/upload-inspector"
        for setup, parent in (
            ("", "0"),
            ("signal.signal(signal.SIGXCPU, signal.SIG_IGN)", str(os.getpid())),
            (
                "resource.setrlimit(resource.RLIMIT_CPU, (1,1))",
                str(os.getpid()),
            ),
        ):
            with self.subTest(setup=setup):
                result = subprocess.run(
                    [
                        sys.executable,
                        "-I",
                        "-c",
                        f"import os,resource,signal,sys\nsignal.signal(signal.SIGXFSZ,signal.SIG_DFL)\n{setup}\nos.execve(sys.argv[1],sys.argv[1:],{{}})",
                        binary,
                        parent,
                    ],
                    input=b"text/plain\0ok",
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(result.stdout or result.stderr)

    def test_checked_text(self) -> None:
        def run() -> None:
            result = subprocess.run(
                [
                    "services/gateway/inspection/upload-inspector",
                    str(os.getpid()),
                ],
                env={},
                capture_output=True,
                input=b"text/plain\0" + b"x" * 65536,
                timeout=10,
                check=True,
            )
            self.assertFalse(result.stdout or result.stderr)

        measure("inspector", run)

    def test_only_complete_formats_exit_successfully(self) -> None:
        for declaration, data, expected in (
            (b"text/plain", b"Galadril evidence\n", 0),
            (b"application/json", b'{"a":1}', 0),
            (b"text/csv", b"name,price\nA,20\n", 0),
            (b"text/csv", b"a,b\n=FUNC(1),value\n", 1),
            (b"text/plain", b"short\0binary", 1),
            (b"application/pdf", b"%PDF-1.6\n%%EOF", 1),
        ):
            with self.subTest(declaration=declaration):
                process = subprocess.run(
                    [
                        "services/gateway/inspection/upload-inspector",
                        str(os.getpid()),
                    ],
                    env={},
                    capture_output=True,
                    input=declaration + b"\0" + data,
                    timeout=10,
                    check=False,
                )
                self.assertEqual(process.returncode, expected)
                self.assertFalse(process.stdout or process.stderr)


if __name__ == "__main__":
    drop_supervisor_privileges()
    unittest.main()
