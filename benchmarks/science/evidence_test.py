"""Exercise the actual test runner's private evidence boundary."""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from science.evidence import output_directory, publish


class EvidenceTest(unittest.TestCase):
    def test_scoped_output_is_single_assignment(self) -> None:
        root = output_directory()
        publish("prior.bin", b"first")
        with self.assertRaises(FileExistsError):
            publish("prior.bin", b"replacement")
        self.assertEqual((root / "prior.bin").read_bytes(), b"first")

    def test_reject_other_roots_and_non_leaf_names(self) -> None:
        for name in ("", ".", "..", "a/b", "/absolute", "../sibling", "./a"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                publish(name, b"wrong")
        with TemporaryDirectory() as work:
            with patch.dict(os.environ, {"TEST_UNDECLARED_OUTPUTS_DIR": work}):
                with self.assertRaises(ValueError):
                    publish("prior.bin", b"wrong")
            self.assertEqual(list(Path(work).iterdir()), [])

    def test_refuse_links_even_if_the_destination_is_missing(self) -> None:
        link = output_directory() / "outside.bin"
        with TemporaryDirectory() as work:
            destination = Path(work) / "missing"
            link.symlink_to(destination)
            try:
                with self.assertRaises(FileExistsError):
                    publish(link.name, b"wrong")
                self.assertFalse(destination.exists())
            finally:
                link.unlink()


if __name__ == "__main__":
    unittest.main()
