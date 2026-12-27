"""Preserve actual MongoDB documents and multiplicities across import/export."""

import unittest
from io import BytesIO

from eskg.gtfs.mongo import collection, selected
from eskg.gtfs.seed import Record


class MongoTest(unittest.TestCase):
    def test_exact_frozen_collections(self) -> None:
        self.assertEqual(len(selected("mongo")), 10)
        self.assertEqual(selected("live_4"), ("CALENDAR", "SHAPES"))
        self.assertFalse(selected("rotation_4"))
        self.assertFalse(selected("json"))

    def test_keys_and_duplicate_documents(self) -> None:
        line = (
            b'{"_id":{"$oid":"1234567890abcdef12345678"},"key":"0004","x":""}\n'
        )
        rows: list[Record] = [{"key": "0004", "x": None}] * 2
        self.assertEqual(collection(BytesIO(line + line), rows), rows)
        for raw in (
            line,
            line * 3,
            line + line.replace(b"0004", b"4"),
            line.replace(b"_id", b"oops"),
        ):
            with self.assertRaises(ValueError):
                collection(BytesIO(raw), rows)


if __name__ == "__main__":
    unittest.main()
