"""Lossless lexical adapters and explicit publisher format coverage."""

import unittest

from eskg.gtfs.distribution import checked_rows, decode, differences
from eskg.gtfs.generated import layout
from eskg.gtfs.scenarios import TABLES, profiles
from eskg.gtfs.seed import Record


class DistributionTest(unittest.TestCase):
    def test_mongo_transport_profiles(self) -> None:
        for i, original in enumerate(profiles()[-5:]):
            assignment = layout(f"rotation_{i}")
            self.assertEqual(list(assignment), list(TABLES))
            self.assertEqual(
                list(assignment.values()),
                ["json" if f == "mongo" else f for f in original],
            )
        with self.assertRaises(ValueError):
            layout("mongo")

    def test_same_keys_in_all_transports(self) -> None:
        for fmt, raw in (
            ("json", b'[{"a":"0002","b":""}]'),
            ("xml", b"<Category><Record><a>0002</a><b/></Record></Category>"),
            ("xml", b"<Category><Record><a>0002</a></Record></Category>"),
            ("sql", b"a\tb\n0002\tNULL\n"),
            ("csv", b"a,b\n0002,\n"),
        ):
            self.assertEqual(
                list(decode(fmt, raw, ("a", "b"))), [{"a": "0002", "b": None}]
            )

    def test_column_bags_are_order_independent_and_preserve_lexical_changes(
        self,
    ) -> None:
        original: list[Record] = [{"id": "1", "x": "3"}, {"id": "2", "x": "4"}]
        converted: list[Record] = [
            {"id": "2", "x": "4.00"},
            {"id": "1", "x": "3"},
        ]
        self.assertEqual(differences(original, original[::-1]), {})
        self.assertEqual(differences(original, converted), {"x": 1})

    def test_file_equivalence_consumes_each_reference_row_once(self) -> None:
        expected: list[Record] = [{"id": "1"}, {"id": "2"}]
        self.assertEqual(checked_rows("T", iter(expected), expected), expected)
        for bad in (expected[:1], expected[::-1], expected + expected):
            with self.assertRaises(ValueError):
                checked_rows("T", iter(expected), bad)

    def test_refuse_changed_columns_and_bad_shapes(self) -> None:
        for fmt, raw in (
            ("json", b'[{"a":"x","extra":"y"}]'),
            ("xml", b"<Category><Record><a>0</a><a>1</a></Record></Category>"),
            ("sql", b"a\tb\n1\t2\n"),
            ("csv", b"a\n1,2\n"),
        ):
            with self.assertRaises(ValueError):
                list(decode(fmt, raw, ("a",)))


if __name__ == "__main__":
    unittest.main()
