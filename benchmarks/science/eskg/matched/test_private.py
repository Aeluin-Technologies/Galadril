"""Private source and label-separation regressions on invented histories."""

import hashlib
import tempfile
import unittest
from pathlib import Path

from private_source import binding


class BindingTest(unittest.TestCase):
    def test_denial_target_lifecycle(self) -> None:
        """A neutral alias is never left behind on exceptions."""
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            source = root / "original"
            source.write_bytes(b"invented")
            source.chmod(0o600)
            digest = hashlib.sha256(b"invented").hexdigest()
            with self.assertRaises(InterruptedError):
                with binding(source, 8, digest) as (alias, _):
                    self.assertTrue(alias.samefile(source))
                    self.assertEqual(alias.name, "source")
                    raise InterruptedError
            self.assertFalse((root / "source").exists())
            for length, identity in [(1, digest), (8, "invalid")]:
                with self.assertRaises(ValueError):
                    with binding(source, length, identity):
                        self.fail()
            source.chmod(0o644)
            with self.assertRaises(ValueError):
                with binding(source, 8, digest):
                    self.fail()


if __name__ == "__main__":
    unittest.main()
