"""Protect model staging paths independently of network availability."""

import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from science.pilot import fetch_model


class FetchModelTest(unittest.TestCase):
    def test_verified_script_cannot_escape_through_link(self) -> None:
        data = b"reviewed"
        pins = {"tools/tools.py": sha256(data).hexdigest()}
        with (
            TemporaryDirectory() as work,
            patch.object(fetch_model, "source_pins", return_value=pins),
            patch.object(fetch_model, "download", return_value=[data]),
        ):
            root = Path(work) / "model"
            root.mkdir()
            (root / "tools").symlink_to(work, target_is_directory=True)
            with self.assertRaises(ValueError):
                fetch_model.stage(root)
            self.assertFalse((Path(work) / "tools.py").exists())
            (root / "tools").unlink()
            fetch_model.stage(root)
            self.assertEqual((root / "tools/tools.py").read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
