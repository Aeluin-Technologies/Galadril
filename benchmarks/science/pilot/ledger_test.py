"""A replay must explain every changed stream before qualification."""

import unittest
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from science.pilot.ledger import mismatches


class LedgerTest(unittest.TestCase):
    def test_exact_streams_include_terminal_newlines(self) -> None:
        with TemporaryDirectory() as work:
            folder = Path(work)
            first = folder / "river.in"
            second = folder / "river.out"
            first.write_bytes(b"input\n")
            second.write_bytes(b"output\n")
            manifest = "".join(
                f"{sha256(p.read_bytes()).hexdigest()}  ./{p.name}\n"
                for p in (first, second)
            )
            receipt = BytesIO()
            self.assertEqual(
                mismatches(manifest, [first, second], evidence=receipt), []
            )
            self.assertEqual(receipt.getvalue(), manifest.encode("ascii"))
            first.write_bytes(b"input")
            second.write_bytes(b"")
            self.assertEqual(
                mismatches(manifest, [second, first]), ["river.in", "river.out"]
            )

    def test_reject_ambiguous_or_incomplete_inventory(self) -> None:
        name = Path("river.in")
        line = f"{'0' * 64}  ./river.in\n"
        for manifest, files in (
            (line, []),
            (line, [name, name]),
            (line * 2, [name]),
            (line.replace("./", "../"), [name]),
            (line, [name, Path("extra")]),
            ("", []),
        ):
            with self.subTest(manifest=manifest, files=files):
                with self.assertRaises(ValueError):
                    mismatches(manifest, files)


if __name__ == "__main__":
    unittest.main()
