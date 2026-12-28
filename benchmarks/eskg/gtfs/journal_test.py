"""GTFS revisions must expose only the expected exact references and payloads."""

import sys
import unittest
from pathlib import Path

from eskg.gtfs.journal_adapter import check, expected, run_case
from eskg.gtfs.scenarios import Feed, Operation, edits
from eskg.gtfs.seed import Tables, fixture

PROGRAM = Path(sys.argv.pop(1)).absolute()


class JournalTest(unittest.TestCase):
    def test_exact_cuts_across_batch_boundaries(self) -> None:
        tables: Tables = {
            "ROUTES": [{"route_id": "r", "agency_id": "a"}],
            "CALENDAR": [{"service_id": "s", "monday": "0"}],
            "TRIPS": [
                {"trip_id": str(i), "route_id": "r", "service_id": "s"}
                for i in range(4097)
            ],
        }
        base = fixture(tables)
        for op in Operation:
            change = edits(base, op, 100)
            run_case(PROGRAM, tables, base, change, Feed.EXPLICIT)
        for feed in Feed:
            result = run_case(
                PROGRAM, tables, base, edits(base, Operation.DELETE, 100), feed
            )
            self.assertEqual(result["replay_check"], "separate-two-cut")
            self.assertEqual(result["retire"], 4099)
            run_case(
                PROGRAM, tables, base, edits(base, Operation.MODIFY, 0), feed
            )

    def test_substituted_payloads_and_addresses_fail(self) -> None:
        original = {
            "ROUTES/r": b'{"route_id":"r"}',
            "CALENDAR/s": b'{"monday":"0"}',
        }
        updated = {"CALENDAR/s": b'{"monday":"1"}'}
        truth = expected(original, updated)
        check(truth, original, updated)
        for corrupted in (
            truth[:-1],
            truth + truth,
            truth.replace(b"CALENDAR/s", b"CALENDAR/q"),
            truth.replace(b"v2", b"v1"),
            truth.replace(b"monday", b"sunday"),
        ):
            with self.assertRaises(ValueError):
                check(corrupted, original, updated)


if __name__ == "__main__":
    unittest.main()
