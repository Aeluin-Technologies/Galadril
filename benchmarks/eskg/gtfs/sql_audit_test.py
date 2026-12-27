"""Semantic versus lexical GTFS SQL import controls."""

import unittest

from eskg.gtfs.seed import Record
from eskg.gtfs.sql_audit import audit_table, classify


class SQLAuditTest(unittest.TestCase):
    def test_numeric_differences_remain_distinct(self) -> None:
        self.assertEqual(classify("40.4", "40.400000000000000"), "lexical_only")
        self.assertEqual(
            classify("40.1234567890123451", "40.123456789012345"), "rounded"
        )
        self.assertEqual(classify("4000", "999.999999999999999"), "saturated")
        self.assertEqual(classify("1", "2"), "other_numeric")
        self.assertEqual(classify(None, "0"), "null_change")
        self.assertEqual(classify("1", "nan"), "invalid_numeric")

    def test_keyed_comparison_rejects_multiplicity_and_finds_permutations(
        self,
    ) -> None:
        rows: list[Record] = [
            {"stop_id": "01", "stop_lat": "1"},
            {"stop_id": "02", "stop_lat": "2"},
        ]
        self.assertEqual(audit_table("STOPS", rows, rows[::-1]), {})
        swapped: list[Record] = [
            {"stop_id": "01", "stop_lat": "2"},
            {"stop_id": "02", "stop_lat": "1"},
        ]
        self.assertEqual(
            audit_table("STOPS", rows, swapped)["stop_lat"]["other_numeric"], 2
        )
        unknown: Record = {"stop_id": "1", "stop_lat": "1"}
        for damaged in (rows[:1], rows[:1] * 2, [unknown, rows[1]]):
            with self.assertRaises(ValueError):
                audit_table("STOPS", rows, damaged)


if __name__ == "__main__":
    unittest.main()
