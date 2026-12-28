"""Reject unsafe archives before consuming any graph."""

import io
import tarfile
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from eskg.graphalytics.archive import unpack


class InventoryTest(unittest.TestCase):
    def test_only_unique_regular_files(self) -> None:
        for names in (["../v"], ["/v"], ["a/v", "b/v"], ["v"]):
            with self.subTest(names=names), TemporaryDirectory() as work:
                source = io.BytesIO()
                with tarfile.open(fileobj=source, mode="w") as archive:
                    for name in names:
                        item = tarfile.TarInfo(name)
                        item.size = 2
                        archive.addfile(item, io.BytesIO(b"1\n"))
                source.seek(0)
                if names == ["v"]:
                    unpack(source, Path(work))
                    self.assertEqual((Path(work) / "v").read_bytes(), b"1\n")
                else:
                    with self.assertRaises(ValueError):
                        unpack(source, Path(work))

    def test_links_rejected(self) -> None:
        with TemporaryDirectory() as work:
            source = io.BytesIO()
            with tarfile.open(fileobj=source, mode="w") as archive:
                item = tarfile.TarInfo("v")
                item.type = tarfile.SYMTYPE
                item.linkname = "/outside"
                archive.addfile(item)
            source.seek(0)
            with self.assertRaises(ValueError):
                unpack(source, Path(work))


if __name__ == "__main__":
    unittest.main()
