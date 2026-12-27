"""Private qualification pins must cover every executable input."""

import unittest

from eskg.snb.interactive.inputs import (
    COMPLEX,
    SHORT,
    UPDATES,
    PINS,
    artifacts,
    workload,
)


class InputsTest(unittest.TestCase):
    def test_exact_pins(self) -> None:
        self.assertEqual(set(artifacts()), set(PINS))
        for size, digest in PINS.values():
            self.assertGreater(size, 0)
            self.assertRegex(digest, r"^[a-f0-9]{64}$")

    def test_coverage_and_timing_are_independent(self) -> None:
        header = "operation_type|scheduled_start_time|actual_start_time|execution_duration_MILLISECONDS|result_code|original_start_time"
        operations = sorted(COMPLEX | SHORT | UPDATES)
        self.assertEqual(len(operations), 29)
        rows = [f"{name}|0|999|1|0|0" for name in operations]
        on_time = workload([header, *rows], 29)
        self.assertEqual(on_time.missing_types, [])
        late = "LdbcQuery1|0|1000|1|0|0"
        self.assertTrue(
            workload(
                [header, *rows[:18], rows[-1], late], 20
            ).starts_within_target
        )
        delayed = workload([header, *rows, late, late], 31)
        self.assertFalse(delayed.starts_within_target)
        self.assertEqual(delayed.missing_types, [])
        sparse = workload([header, *rows[:-1]], 28)
        self.assertEqual(sparse.missing_types, [operations[-1]])
        self.assertTrue(sparse.starts_within_target)

    def test_driver_evidence(self) -> None:
        header = "operation_type|scheduled_start_time|actual_start_time|execution_duration_MILLISECONDS|result_code|original_start_time"
        read = "LdbcQuery1|0|1|1|12|0"
        write = "LdbcUpdate3AddCommentLike|0|1|2|0|0"
        summary = workload([header, read, write], 2)
        self.assertEqual(len(summary.operations), 2)
        self.assertEqual(summary.operations["LdbcQuery1"].p95_ms, 1)
        self.assertEqual(
            summary.operations["LdbcUpdate3AddCommentLike"].p95_ms, 2
        )
        self.assertEqual(summary.operations["LdbcQuery1"].returned_rows, 12)
        self.assertEqual(
            summary.operations["LdbcUpdate3AddCommentLike"].returned_rows, 0
        )
        self.assertEqual(summary.late_starts, 0)
        late = workload([header, read, write.replace("|0|1|", "|0|1000|")], 2)
        self.assertEqual(late.late_starts, 1)
        for rows in (
            [read, read],
            [read.replace("|12|", "|-1|"), write],
            [read.replace("LdbcQuery1", "LdbcQuery99"), write],
            [
                read,
                write.replace("LdbcUpdate3AddCommentLike", "LdbcUpdateInvalid"),
            ],
            [read, write.replace("|2|", "|-1|")],
            [write, write],
            [read, write.replace("|0|0", "|1|0")],
            [write],
            [],
        ):
            with self.assertRaises(ValueError):
                workload([header, *rows], 2)


if __name__ == "__main__":
    unittest.main()
