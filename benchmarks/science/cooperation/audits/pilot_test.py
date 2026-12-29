"""Constrain the manual pre-outcome pilot export to local regular files."""

import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from science.cooperation.audits.pilot import export


class PilotTest(unittest.TestCase):
    """Cover traversal, link refusal and the byte contract of the export."""

    def setUp(self) -> None:
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve(strict=True)
        self.folder = self.root / "pilot"
        self.folder.mkdir()
        self.model = self.folder / "model.json"

    def test_refuse_parent_step_and_linked_ancestor(self) -> None:
        self.model.write_bytes(b"invalid")
        alias = self.root / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "directory"):
            export(alias / "pilot")
        with self.assertRaisesRegex(ValueError, "parent step"):
            export(self.folder / ".." / "pilot")

    def test_refuse_leaf_link_and_directory_before_digest(self) -> None:
        target = self.root / "other"
        target.write_bytes(b"invalid")
        self.model.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "regular"):
            export(self.folder)
        self.model.unlink()
        self.model.mkdir()
        with self.assertRaisesRegex(ValueError, "regular"):
            export(self.folder)

    def test_refuse_large_file_and_digest_mismatch(self) -> None:
        with self.model.open("wb") as stream:
            stream.truncate(6_000_001)
        with self.assertRaisesRegex(ValueError, "size"):
            export(self.folder)
        self.model.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Unexpected pilot artifact"):
            export(self.folder)

    def test_export_only_the_five_inputs(self) -> None:
        raw = {
            "model.json": b"model",
            "flat.json": b"flat",
            "projected.jsonl": b"",
            "decisions.jsonl": b"",
            "receipts.jsonl": b"",
        }
        for name, content in raw.items():
            (self.folder / name).write_bytes(content)
        (self.folder / "responses.jsonl").symlink_to(self.root / "absent")
        pins = {k: sha256(v).hexdigest() for k, v in raw.items()}
        with patch("science.cooperation.audits.pilot._DIGESTS", pins):
            self.assertEqual(export(self.folder), b"model\nflat\n")


if __name__ == "__main__":
    unittest.main()
