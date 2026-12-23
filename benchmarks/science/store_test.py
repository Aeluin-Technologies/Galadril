"""Integrity, aliases and interrupted materialization."""

import hashlib
import os
import unittest
from contextlib import chdir
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from science.contracts import Artifact
from science.files import regular_reader
from science.store import Dataset, materialize, verify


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

    def test_cache_cannot_follow_links_or_parent_steps(self) -> None:
        with TemporaryDirectory() as work:
            root = Path(work)
            outside = root / "outside"
            outside.mkdir()
            (outside / "archive.zip").write_bytes(b"abc")
            alias = root / "alias"
            alias.symlink_to(outside, target_is_directory=True)
            with self.assertRaises(ValueError):
                verify(self.pin, alias / "archive.zip")
            with patch(
                "science.store.download", return_value=BytesIO(b"abc")
            ) as fetch:
                for cache in (
                    alias,
                    alias / "cache",
                    root / "new" / ".." / "outside",
                ):
                    with (
                        self.subTest(cache=cache),
                        self.assertRaises(ValueError),
                    ):
                        materialize(self.pin, cache)
                fetch.assert_not_called()
            self.assertEqual(list(outside.iterdir()), [outside / "archive.zip"])
            self.assertFalse((root / "new").exists())

    def test_cache_identity_survives_path_swap(self) -> None:
        with TemporaryDirectory() as work:
            root = Path(work)
            cache = root / "private" / "cache"
            outside = root / "other"
            outside.mkdir()
            original = root / "moved"

            def swap(url: str) -> BytesIO:
                self.assertEqual(url, self.pin.url)
                cache.rename(original)
                cache.symlink_to(outside, target_is_directory=True)
                return BytesIO(b"abc")

            with (
                patch("science.store.download", side_effect=swap),
                self.assertRaises(ValueError),
            ):
                materialize(self.pin, cache)
            self.assertEqual(list(outside.iterdir()), [])
            self.assertEqual(
                list(original.iterdir()), [original / self.pin.sha256]
            )

    def test_only_fixed_anchors_open_without_a_directory_descriptor(
        self,
    ) -> None:
        with TemporaryDirectory() as work:
            folder = Path(work).resolve(strict=True)
            data = folder / "test archive.zip"
            data.write_bytes(b"abc")
            with patch("science.files.os.open", wraps=os.open) as opening:
                with regular_reader(data, root=folder) as stream:
                    self.assertEqual(stream.read(), b"abc")
                with chdir(folder), regular_reader(data, root=folder) as stream:
                    self.assertEqual(stream.read(), b"abc")
            anchors = [
                str(call.args[0])
                for call in opening.call_args_list
                if "dir_fd" not in call.kwargs
            ]
            self.assertEqual(anchors, ["/", "."])

    def test_reference_root_is_an_exact_boundary(self) -> None:
        with TemporaryDirectory() as work:
            folder = Path(work).resolve(strict=True)
            reference = folder / "reference"
            reference.mkdir()
            source = reference / "public"
            source.write_bytes(b"abc")
            alias = folder / "alias"
            alias.symlink_to(reference, target_is_directory=True)
            with regular_reader(source, root=reference) as stream:
                self.assertEqual(stream.read(), b"abc")
            for path, anchor in (
                (alias / "public", alias),
                (source, alias),
                (reference / ".." / "reference" / "public", reference),
                (alias / "public", reference),
            ):
                with (
                    self.subTest(path=path, anchor=anchor),
                    self.assertRaises(ValueError),
                    regular_reader(path, root=anchor),
                ):
                    self.fail("Invalid reference accepted")

    def test_untrusted_cache_permissions(self) -> None:
        with TemporaryDirectory() as work:
            cache = Path(work)
            cache.chmod(0o770)
            with (
                patch("science.store.download") as fetch,
                self.assertRaises(ValueError),
            ):
                materialize(self.pin, cache)
            fetch.assert_not_called()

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
