"""Public Madrid archive and query roster controls."""

import unittest
from hashlib import sha1
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from eskg.gtfs.source import PREFIX, QUERIES, Member, inspect_archive, inventory


class SourceTest(unittest.TestCase):
    def test_queries_and_mapping_coverage(self) -> None:
        files = inventory()
        self.assertEqual(len(files), 43)
        self.assertEqual(len(set(QUERIES)), 30)
        self.assertTrue(set(QUERIES).issubset(files))
        self.assertIn("queries/simple/q12.rq", files)
        self.assertIn("mappings/gtfs.xr2rml.ttl", files)

    def test_members_checked_by_name_size_and_git_identity(self) -> None:
        wanted = {
            "a": Member(
                sha1(b"blob 1\x00a", usedforsecurity=False).hexdigest(), 1
            )
        }
        with TemporaryDirectory() as root:
            path = Path(root) / "source.zip"
            for name, value in (("x", b"a"), ("a", b"b"), ("a", b"ab")):
                with ZipFile(path, "w") as archive:
                    archive.writestr(PREFIX + name, value)
                with self.assertRaises(ValueError):
                    inspect_archive(path, wanted)
            with ZipFile(path, "w") as archive:
                archive.writestr(PREFIX + "a", b"a")
            self.assertEqual(inspect_archive(path, wanted), {"a": b"a"})


if __name__ == "__main__":
    unittest.main()
