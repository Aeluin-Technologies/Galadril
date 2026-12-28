"""Balanced order and nonempty supplemental change controls."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from eskg.gtfs.maintenance import compare, snapshot
from eskg.gtfs.materialize import Rule
from eskg.gtfs.scenarios import RATES, TABLES, Feed, Fixture, Operation, edits
from eskg.gtfs.seed import Tables
from eskg.gtfs.trials import measure, order, treatment


class TrialsTest(unittest.TestCase):
    def test_strictly_balanced_reproducible_orders(self) -> None:
        schedules: set[tuple[bool, ...]] = set()
        for scale in (1, 10):
            for feed in Feed:
                for op in Operation:
                    for rate in RATES:
                        pairs = order(scale, feed, op, rate)
                        self.assertEqual(pairs, order(scale, feed, op, rate))
                        self.assertEqual(len(pairs), 10)
                        self.assertEqual(sum(pairs), 5)
                        schedules.add(pairs)
        self.assertGreater(len(schedules), 10)

    def test_supplement_never_changes_original_rounding(self) -> None:
        for n in (1, 5, 13, 50, 100):
            base = Fixture(
                tuple(str(i) for i in range(n)),
                tuple((str(i), "0") for i in range(n)),
                tuple((str(i), str(i), str(i)) for i in range(n)),
            )
            for op in Operation:
                for rate in RATES:
                    original = edits(base, op, rate)
                    case = treatment(base, op, rate)
                    self.assertEqual(
                        case.selected, max(original.selected, int(rate > 0))
                    )
                    self.assertEqual(bool(case.events), rate > 0)
                    if original.selected or rate == 0:
                        self.assertEqual(case, original)
        self.assertEqual(
            edits(Fixture((), (("s", "0"),), ()), Operation.MODIFY, 5).selected,
            0,
        )

    def test_zero_rate_still_reconciles_every_feed(self) -> None:
        tables: Tables = {table: [] for table in TABLES}
        tables["AGENCY"] = [{"agency_id": "a"}]
        tables["FEED_INFO"] = [{"feed_publisher_name": "publisher"}]
        tables["ROUTES"] = [{"route_id": "r", "agency_id": "a"}]
        tables["CALENDAR"] = [{"service_id": "s", "monday": "0"}]
        tables["TRIPS"] = [{"trip_id": "t", "route_id": "r", "service_id": "s"}]
        maps = (
            Rule(
                "CALENDAR", "urn:s:{service_id}", "<urn:p>", reference="monday"
            ),
        )
        base = Fixture(("r",), (("s", "0"),), (("t", "r", "s"),))
        with TemporaryDirectory() as work:
            root = Path(work)
            first = snapshot(root / "before", maps, tables)
            for feed in Feed:
                for rate in (0, 5):
                    change = treatment(base, Operation.MODIFY, rate)
                    case = root / f"{feed}-{rate}"
                    case.mkdir()
                    inc, a = measure(
                        case / "candidate",
                        maps,
                        tables,
                        base,
                        change,
                        feed,
                        first,
                    )
                    full, b = measure(
                        case / "full", maps, tables, base, change, feed, None
                    )
                    compare(inc, full)
                    self.assertEqual(inc.writes, int(rate > 0))
                    self.assertEqual(full.writes, 1)
                    self.assertGreater(a["detection_ns"], 0)
                    for metrics in (a, b):
                        self.assertGreater(metrics["admission_ns"], 0)
                        self.assertGreaterEqual(
                            metrics["wall_ns"], metrics["segments_ns"]
                        )


if __name__ == "__main__":
    unittest.main()
