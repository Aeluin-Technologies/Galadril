"""Exact controls for TGB masks, occurrence identity and independent replay."""

import unittest
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from eskg.tgb.replay import Layout, capture, compare, cuts, rows
from eskg.tgb.source import Dataset, Members

HEAD = b"ts,head,tail,relation\n"
BODY = HEAD + b"10,0,1,1\n10,0,1,1\n20,1,2,2\n30,2,0,1\n30,2,1,1\n"


class ReplayTest(unittest.TestCase):
    def test_interpolated_cuts_and_inverse_multiplicity(self) -> None:
        # Four equally spaced originals, then the same ordered times twice.
        times = (10, 20, 30, 40)
        self.assertEqual(cuts(4, 1, times.__getitem__), (31, 35))
        self.assertEqual(cuts(4, 2, times.__getitem__), (30, 39))
        self.assertEqual(cuts(5, 1, (10, 10, 20, 30, 30).__getitem__), (28, 30))

    def test_strict_timestamp_order_and_schema(self) -> None:
        for payload in (
            BODY + b"5,0,1,1\n",
            HEAD + b"1,2,3\n",
            HEAD + b"1,2,3,4,5\n",
            HEAD + b"1,2,3,-4\n",
            HEAD + b"1,2.1,3,4\n",
            HEAD + b"1," + b"9" * 300 + b",3,4\n",
            HEAD,
        ):
            with (
                self.subTest(length=len(payload)),
                self.assertRaises(ValueError),
            ):
                list(rows(BytesIO(payload), 4))

    def test_duplicate_rows_ties_reload_and_corruption(self) -> None:
        data = BytesIO()
        with ZipFile(data, "w") as archive:
            archive.writestr("events", BODY)
            archive.writestr("types", "node_id,type\n0,0\n1,0\n2,1\n")
        members = Members("events", "types")
        with TemporaryDirectory() as root, ZipFile(data) as archive:
            spool = Path(root) / "facts"
            layout = Layout(Dataset.GITHUB, 5, 3, 3, 2, 2)
            result = capture(archive, members, layout, spool)
            self.assertEqual(result.splits, (3, 2, 0))
            self.assertEqual(result.relations, {1: 4, 2: 1})
            self.assertEqual(compare(archive, members, result, spool), 3)
            for invalid in (
                replace(result, checkpoints={}),
                replace(result, relations={1: 5}),
                replace(result, splits=(4, 1, 0)),
            ):
                with self.assertRaises(ValueError):
                    compare(archive, members, invalid, spool)
            with spool.open("r+b") as output:
                output.write(b"\xff")
            with self.assertRaises(ValueError):
                compare(archive, members, result, spool)

    def test_incomplete_node_types_and_wrong_public_counts_fail(self) -> None:
        for count, types in (
            (6, "0,0\n1,1\n2,1\n"),
            (5, "0,0\n1,1\n"),
            (5, "0,0\n1,1\n1,1\n"),
        ):
            data = BytesIO()
            with ZipFile(data, "w") as output:
                output.writestr("facts", BODY)
                output.writestr("types", "node_id,type\n" + types)
            with (
                TemporaryDirectory() as root,
                ZipFile(data) as archive,
                self.assertRaises(ValueError),
            ):
                capture(
                    archive,
                    Members("facts", "types"),
                    Layout(Dataset.GITHUB, count, 3, 3, 2, 2),
                    Path(root) / "facts",
                )


if __name__ == "__main__":
    unittest.main()
