"""Dependent source rows must follow cloned and withdrawn GTFS keys."""

import unittest

from eskg.gtfs.scenarios import TABLES, Operation, edits
from eskg.gtfs.seed import Tables, fixture
from eskg.gtfs.successor import expand


class Expansions(unittest.TestCase):
    def test_child_copies_and_deletes(self) -> None:
        tables: Tables = {table: [] for table in TABLES}
        tables["TRIPS"] = [
            {
                "route_id": "r",
                "trip_id": "t",
                "service_id": "s",
                "shape_id": "h",
            }
        ]
        tables["ROUTES"] = [{"route_id": "r"}]
        tables["STOP_TIMES"] = [{"trip_id": "t", "stop_id": "z"}]
        tables["FREQUENCIES"] = [{"trip_id": "t"}]
        tables["SHAPES"] = [{"shape_id": "h"}]
        tables["STOPS"] = [
            {"stop_id": "z", "parent_station": "y"},
            {"stop_id": "y", "parent_station": None},
        ]
        tables["CALENDAR"] = [{"service_id": "s", "monday": "1"}]
        tables["CALENDAR_DATES"] = [{"service_id": "s", "date": "20240101"}]
        base = fixture(tables)
        for op in Operation:
            no_change = edits(base, op, 0)
            self.assertEqual(expand(tables, no_change), tables)
            changed = edits(base, op, 100)
            result = expand(tables, changed)
            self.assertEqual(fixture(result).rows(), changed.after.rows())
            if op == Operation.DELETE:
                self.assertFalse(any(result.values()))
            if op in (Operation.CREATE, Operation.MIXED):
                for name in ("STOP_TIMES", "FREQUENCIES"):
                    self.assertCountEqual(
                        [r["trip_id"] for r in result[name]],
                        ["t", "eskg-copy:t"],
                    )
                self.assertEqual(result["STOPS"], tables["STOPS"])
        self.assertEqual(base, fixture(tables))


if __name__ == "__main__":
    unittest.main()
