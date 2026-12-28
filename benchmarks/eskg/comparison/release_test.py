"""Require the complete upstream binary identity before unpacking."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from eskg.comparison.release import verify


class ReleaseTest(unittest.TestCase):
    def test_refuse_substitution(self) -> None:
        with TemporaryDirectory() as root:
            artifact = Path(root) / "wrong.deb"
            artifact.write_bytes(b"not the release")
            with self.assertRaises(ValueError):
                verify(artifact)


if __name__ == "__main__":
    unittest.main()
