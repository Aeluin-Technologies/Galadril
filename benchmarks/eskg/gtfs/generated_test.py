"""Refuse incomplete, ambiguous or malformed official GTFS output."""

import unittest
from io import BytesIO
from pathlib import Path
from tarfile import TarFile, TarInfo
from tempfile import TemporaryDirectory

from eskg.gtfs.generated import (
    SCALE_10,
    SCALE_100,
    SCALE_ONE,
    distribution_script,
    generated_csv,
    inspect_csv,
    verify_counts,
    verify_identity,
)
from eskg.gtfs.scenarios import TABLES


def _write(path: Path, names: tuple[str, ...], content: bytes) -> None:
    with TarFile.open(path, "w") as archive:
        for name in names:
            member = TarInfo(name + ".csv")
            member.size = len(content)
            archive.addfile(member, BytesIO(content))


class GeneratedTest(unittest.TestCase):
    def test_frozen_hashes_and_safe_assignments_in_each_scale(self) -> None:
        for scale, hashes in ((1, SCALE_ONE), (10, SCALE_10), (100, SCALE_100)):
            for profile in ("rotation_0", "xml", "sql", "json"):
                script = distribution_script(scale, profile)
                for name, digest in hashes.items():
                    self.assertIn(f"{digest}  {name}.csv", script)
                self.assertNotIn("@FROZEN@", script)
                self.assertNotIn("@ASSIGNMENT@", script)
        with self.assertRaises(ValueError):
            distribution_script(100, "bad-profile")

    def test_mismatched_scale_rejected(self) -> None:
        with self.assertRaises(ValueError):
            verify_counts(1, dict.fromkeys(TABLES, 1))
        with self.assertRaises(ValueError):
            verify_counts(0, dict.fromkeys(TABLES, 0))

    def test_changed_scale_one_files_rejected(self) -> None:
        verify_identity(1, SCALE_ONE.copy())
        for key in TABLES:
            with self.assertRaises(ValueError):
                verify_identity(1, {**SCALE_ONE, key: "0" * 64})

    def test_exact_roster(self) -> None:
        with TemporaryDirectory() as root:
            path = Path(root) / "sources.tar"
            for names in (
                TABLES[1:],
                TABLES + TABLES[:1],
                ("../AGENCY",) + TABLES[1:],
            ):
                _write(path, names, b"id,value\n1,x\n")
                with self.assertRaises(ValueError):
                    generated_csv(path)
            for raw in (b"id,id\n1,2\n", b"id,value\n1\n", b"id,value\n"):
                _write(path, TABLES, raw)
                with self.assertRaises(ValueError):
                    generated_csv(path)
            _write(path, TABLES, b'id,value\n1,\n2,"a,b"\n')
            tables, identities = generated_csv(path)
            self.assertEqual(len(identities), 10)
            scan = inspect_csv(path)
            self.assertEqual(scan.identities, identities)
            self.assertEqual(scan.counts, dict.fromkeys(TABLES, 2))
            self.assertFalse(scan.tables)
            self.assertEqual(
                tables["AGENCY"],
                [{"id": "1", "value": None}, {"id": "2", "value": "a,b"}],
            )


if __name__ == "__main__":
    unittest.main()
