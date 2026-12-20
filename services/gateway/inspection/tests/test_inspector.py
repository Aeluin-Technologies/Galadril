"""Exercise the actual production child under Linux syscall confinement."""

import subprocess
import unittest


class IsolatedInspector(unittest.TestCase):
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
    unittest.main()
