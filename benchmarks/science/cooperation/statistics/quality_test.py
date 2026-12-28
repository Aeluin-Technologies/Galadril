"""Development controls for complete-arm accounting and calibration."""

import json
import unittest
from dataclasses import replace
from itertools import product
from math import nan, sqrt, ulp

from science.cooperation.statistics.quality import Record, report


class QualityTest(unittest.TestCase):
    """Use known structural targets and retain unanswered environments."""

    def test_signed_and_null_effects_have_distinct_targets(self) -> None:
        records = [
            Record(-1.0, (1, 0), -0.5, (1.0, 0.0), "ok", 0.25),
            Record(0.0, (0, 1), -0.25, (0.9, 0.1), "ok", 0.0625),
            Record(1.0, (1, 0), None, (0.5, 0.5), "unresolved", 1.0),
            Record(1.0, (0, 1), None, None, "failure", 1.0),
        ]
        result = report(records)
        self.assertEqual(result, report(records[::-1]))
        self.assertEqual(
            result["statuses"], {"ok": 2, "unresolved": 1, "failure": 1}
        )
        self.assertEqual(result["environments"], 4)
        self.assertEqual(result["accepted"], 2)
        self.assertEqual(result["conditional_bias"], 0.125)
        rmse = result["conditional_rmse"]
        assert isinstance(rmse, float)
        self.assertAlmostEqual(rmse, sqrt(0.15625), delta=ulp(sqrt(0.15625)))
        self.assertEqual(result["all_loss"], 2.3125 / 4)
        self.assertEqual(result["bookings"], 8)
        self.assertEqual(result["true_links"], 4)
        self.assertEqual(result["true_nonlinks"], 4)
        self.assertEqual(result["scored"], 6)
        self.assertEqual(result["missing_scores"], 2)
        self.assertEqual(result["ties"], 2)
        self.assertEqual(result["false_links"], 1)
        self.assertEqual(result["false_link_rate"], 1 / 4)
        self.assertEqual(result["brier"], (0.81 + 0.81 + 0.5) / 6)
        json.dumps(result, allow_nan=False)

    def test_ten_bins_preserve_edges_and_ties(self) -> None:
        values = tuple(i / 10 for i in range(11))
        result = report(
            [Record(0.0, (0,) * 11, None, values, "unresolved", 1.0)]
        )
        self.assertEqual(
            result["calibration"],
            [
                {
                    "count": 1 if i < 9 else 2,
                    "mean_score": i / 10 if i < 9 else 0.95,
                    "observed_rate": 0.0,
                }
                for i in range(10)
            ],
        )
        self.assertEqual(result["ece"], 0.5)
        self.assertEqual(result["ties"], 1)
        self.assertEqual(result["false_links"], 5)

    def test_unavailable_evidence_has_no_numeric_substitute(self) -> None:
        record = Record(-1.0, (1,), None, None, "refused", 1.0)
        result = report(
            [record, replace(record, estimate=nan, status="invalid")]
        )
        self.assertEqual(result["accepted"], 0)
        self.assertEqual(result["all_loss"], 1.0)
        self.assertEqual(result["missing_scores"], 2)
        for key in (
            "conditional_bias",
            "conditional_rmse",
            "brier",
            "false_link_rate",
            "ece",
        ):
            self.assertIsNone(result[key])
        self.assertEqual(
            result["calibration"],
            [{"count": 0, "mean_score": None, "observed_rate": None}] * 10,
        )
        json.dumps(result, allow_nan=False)

    def test_exchanging_binary_labels_exchanges_errors(self) -> None:
        """Mirror all pairs including half scores and unresolved effects."""
        for labels in product((0, 1), repeat=2):
            for scores in product((0.0, 0.25, 0.5, 0.75, 1.0), repeat=2):
                direct = report(
                    [Record(0.0, labels, None, scores, "unresolved", 1.0)]
                )
                inverse = report(
                    [
                        Record(
                            0.0,
                            tuple(1 - a for a in labels),
                            None,
                            tuple(1 - p for p in scores),
                            "unresolved",
                            1.0,
                        )
                    ]
                )
                for key in ("ties", "brier", "all_loss"):
                    self.assertEqual(direct[key], inverse[key])
                self.assertEqual(direct["false_links"], inverse["missed_links"])
                self.assertEqual(
                    direct["decided_nonlinks"], inverse["decided_links"]
                )

    def test_reject_incomplete_or_corrupt_grading(self) -> None:
        record = Record(-1.0, (0, 1), -1.0, (0.0, 1.0), "ok", 0.0)
        with self.assertRaises(ValueError):
            report([])
        for change in (
            lambda: replace(record, assignments=(0, 2)),
            lambda: replace(record, assignments=()),
            lambda: replace(record, effect=nan),
            lambda: replace(record, scores=(1.0,)),
            lambda: replace(record, scores=(nan, 0.0)),
            lambda: replace(record, scores=(1.01, 0.0)),
            lambda: replace(record, scores=(-0.01, 0.0)),
            lambda: replace(record, loss=nan),
            lambda: replace(record, loss=1.0),
            lambda: replace(record, estimate=None),
            lambda: replace(record, status=""),
        ):
            with self.assertRaises(ValueError):
                report([change()])


if __name__ == "__main__":
    unittest.main()
