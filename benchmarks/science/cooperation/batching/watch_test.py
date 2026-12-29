"""Exercise the actual worker descriptor boundary without scientific inputs."""

import os
import sys
import unittest
from pathlib import Path

from science.cooperation.batching.watch import supervise
from science.files import directory

_CHECK = """
import errno, os, stat, sys
target = int(os.environ["GALADRIL_WORKER_FD"])
if not stat.S_ISDIR(os.fstat(target).st_mode) or sys.stdin.buffer.read() != b"frame":
    raise SystemExit(1)
try:
    os.fstat(int(sys.argv[1]))
except OSError as error:
    if error.errno != errno.EBADF:
        raise
else:
    raise SystemExit(2)
"""


class WatchTest(unittest.TestCase):
    """Distinguish a permitted descriptor from an inheritable duplicate."""

    def test_only_the_named_descriptor_crosses_the_boundary(self) -> None:
        root = Path.cwd()
        with directory(root, root=root) as descriptor:
            other = os.dup(descriptor)
            try:
                os.set_inheritable(other, True)
                supervise(
                    [sys.executable, "-I", "-S", "-c", _CHECK, str(other)],
                    b"frame",
                    {"GALADRIL_WORKER_FD": str(descriptor)},
                    descriptor=descriptor,
                )
            finally:
                os.close(other)

    def test_refuse_an_unbound_environment_descriptor(self) -> None:
        with self.assertRaises(ValueError):
            supervise(
                [sys.executable, "-I", "-c", "pass"],
                b"",
                {"GALADRIL_WORKER_FD": "42"},
            )


if __name__ == "__main__":
    _ = unittest.main()
