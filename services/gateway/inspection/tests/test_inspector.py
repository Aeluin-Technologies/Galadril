"""Exercise the actual production child under Linux syscall confinement."""

import os
import select
import subprocess
import unittest

from native_measurement import measure
from unprivileged_supervisor import drop_supervisor_privileges


class IsolatedInspector(unittest.TestCase):
    def test_closes_inherited_pipe_before_request(self) -> None:
        reader, writer = os.pipe()
        try:
            with subprocess.Popen(
                ["services/gateway/inspection/upload-inspector"],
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

    def test_checked_text(self) -> None:
        def run() -> None:
            result = subprocess.run(
                ["services/gateway/inspection/upload-inspector"],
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
                    ["services/gateway/inspection/upload-inspector"],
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
