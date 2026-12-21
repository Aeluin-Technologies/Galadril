"""Integrity, aliases and interrupted materialization."""

import hashlib
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from science.contracts import Artifact
from science.store import Dataset, materialize


class StoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.pin = Artifact(
            "one.zip",
            "https://zenodo.org/record/a",
            hashlib.sha256(b"abc").hexdigest(),
            3,
        )

    def test_invalid_is_never_committed(self) -> None:
        with TemporaryDirectory() as work:
            for body in (b"", b"ab", b"abd", b"abcd"):
                with (
                    patch("science.store.download", return_value=BytesIO(body)),
                    self.assertRaises(ValueError),
                ):
                    materialize(self.pin, Path(work))
                self.assertEqual(list(Path(work).iterdir()), [])

    def test_checked_on_every_use(self) -> None:
        with TemporaryDirectory() as work:
            with patch(
                "science.store.download", return_value=BytesIO(b"abc")
            ) as fetch:
                path = materialize(self.pin, Path(work))
                self.assertEqual(materialize(self.pin, Path(work)), path)
                fetch.assert_called_once()
            path.write_bytes(b"bad")
            with self.assertRaises(ValueError):
                materialize(self.pin, Path(work))
            path.unlink()
            path.symlink_to("missing")
            with self.assertRaises(ValueError):
                materialize(self.pin, Path(work))

    def test_private_redirects_and_duplicate_keys(self) -> None:
        with self.assertRaises(ValueError):
            Dataset(
                dataset="demo",
                version="v1",
                source="https://example.org",
                license="terms",
                artifacts=(self.pin, self.pin),
            )
        with self.assertRaises(ValueError):
            materialize(
                Artifact("one", "https://127.0.0.1", self.pin.sha256, 3),
                Path("."),
            )


if __name__ == "__main__":
    unittest.main()
