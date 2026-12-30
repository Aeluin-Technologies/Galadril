"""Fixed controls for paired, post-selection simulation damage accounting."""

import json
import unittest
from dataclasses import replace
from math import inf, isfinite, nan, sqrt

from pydantic import TypeAdapter
from science.cooperation.factorial import lower_bound
from science.cooperation.review_metrics import evaluate
from science.cooperation.statistics.quality import Record, report

_TABLE = TypeAdapter(dict[str, object])


def _row(effect: int, estimate: float | None) -> Record:
    answered = estimate is not None and isfinite(estimate)
    loss = 1.0
    if estimate is not None and isfinite(estimate):
        loss = min(1.0, abs(estimate - effect)) ** 2
    return Record(
        effect,
        (1, 0),
        estimate,
        None,
        "ok" if answered else "unavailable",
        loss,
    )


def _read(result: dict[str, object], *keys: str) -> object:
    value: object = result
    for key in keys:
        value = _TABLE.validate_python(value, strict=True)[key]
    return value


class ReviewMetricsTest(unittest.TestCase):
    """Separate estimates, simulation decisions and protected hits."""

    def test_loss_sign_and_intervals(self) -> None:
        """A tied estimate is answered, while its decision is unresolved."""
        prior = [_row(-1, 0.0), _row(1, 1.0)]
        chosen = [_row(-1, -1.0), _row(1, 0.5)]
        result = evaluate(
            {"B": prior, "S": chosen, "C": chosen},
            baseline="B",
            selected="S",
        )
        self.assertEqual(result["primary_lower95"], lower_bound([1.0, -0.25]))
        comparisons = _TABLE.validate_python(result["comparisons"])
        self.assertEqual(set(comparisons), {"B", "C"})
        pair = _TABLE.validate_python(comparisons["B"])
        self.assertNotIn("primary_lower95", pair)
        self.assertEqual(pair["loss_gain"], 0.375)
        self.assertEqual(pair["loss_improved"], 1)
        self.assertEqual(pair["loss_worsened"], 1)
        self.assertEqual(pair["answers_lost"], 0)
        self.assertEqual(pair["correct_lost"], 1)
        self.assertEqual(pair["harm_upper95"], 1.0)
        interval = TypeAdapter(tuple[float, float]).validate_python(
            pair["loss_gain_ci95"]
        )
        radius = 0.625 * 12.7062047364
        self.assertAlmostEqual(interval[0], 0.375 - radius, places=8)
        self.assertAlmostEqual(interval[1], 0.375 + radius, places=8)
        self.assertEqual(_read(comparisons, "C", "loss_gain_ci95"), (0.0, 0.0))
        self.assertAlmostEqual(
            TypeAdapter(float).validate_python(
                _read(comparisons, "C", "harm_upper95")
            ),
            0.95,
        )
        for field, value in report(prior).items():
            self.assertEqual(_read(result, "arms", "B", field), value)

    def test_transitions_and_conditional_support(self) -> None:
        """Distinguish wrong resolutions, ties and missing estimates."""
        prior = [
            replace(_row(0, 0.0), scores=(1.0, 0.0)),
            replace(_row(-1, -1.0), scores=(0.5, 0.5)),
            _row(1, -1.0),
            _row(0, -0.5),
            _row(1, None),
        ]
        chosen = [
            replace(_row(0, 1.0), scores=(0.5, 0.5)),
            _row(-1, None),
            _row(1, 1.0),
            _row(0, 0.0),
            replace(_row(1, -1.0), scores=(1.0, 0.0)),
        ]
        result = evaluate(
            {"B": prior, "S": chosen}, baseline="B", selected="S"
        )
        pair = _TABLE.validate_python(_read(result, "comparisons", "B"))
        for key, expected in {
            "initially_correct": 2,
            "correct_to_error": 1,
            "correct_lost": 1,
            "harmed": 2,
            "errors_corrected": 1,
            "abstentions_resolved": 2,
            "abstentions_to_error": 1,
            "answers_lost": 1,
            "answers_recovered": 1,
            "common_answers": 3,
            "common_bookings": 2,
            "reference_brier": 0.0,
            "selected_brier": 0.25,
        }.items():
            self.assertEqual(pair[key], expected, key)
        self.assertAlmostEqual(
            TypeAdapter(float).validate_python(pair["reference_rmse"]),
            sqrt(4.25 / 3),
        )
        self.assertAlmostEqual(
            TypeAdapter(float).validate_python(pair["selected_rmse"]),
            sqrt(1 / 3),
        )
        self.assertEqual(_read(result, "arms", "S", "null_errors"), 1)
        self.assertEqual(_read(result, "arms", "B", "null_errors"), 0)

    def test_nonfinite_and_empty_support(self) -> None:
        prior = [_row(0, nan), _row(1, None), _row(-1, inf)]
        chosen = [_row(0, None), _row(1, 0.5), _row(-1, -0.5)]
        result = evaluate(
            {"B": prior, "S": chosen}, baseline="B", selected="S"
        )
        json.dumps(result, allow_nan=False)
        pair = _TABLE.validate_python(_read(result, "comparisons", "B"))
        self.assertEqual(pair["common_answers"], 0)
        self.assertEqual(pair["common_bookings"], 0)
        self.assertEqual(pair["abstentions_resolved"], 0)
        self.assertEqual(pair["answers_recovered"], 2)
        for key in (
            "reference_rmse",
            "selected_rmse",
            "reference_brier",
            "selected_brier",
            "harm_upper95",
            "harm_rate",
        ):
            self.assertIsNone(pair[key], key)
        self.assertEqual(_read(result, "arms", "B", "all_loss"), 1.0)

    def test_refuse_unmatched_populations(self) -> None:
        prior = [_row(0, None), _row(1, None)]
        for arms in (
            {"B": prior},
            {"S": prior},
            {"B": prior[:0], "S": prior[:0]},
            {"B": prior[:1], "S": prior[:1]},
            {"B": prior, "S": prior[:1]},
            {"B": prior, "S": prior, "C": prior[::-1]},
            {"B": prior, "S": [replace(r, assignments=(0, 1)) for r in prior]},
            {"B": [_row(2, None)] * 2, "S": [_row(2, None)] * 2},
        ):
            with self.assertRaises(ValueError):
                evaluate(arms, baseline="B", selected="S")
        with self.assertRaises(ValueError):
            evaluate({"B": prior}, baseline="B", selected="B")


if __name__ == "__main__":
    unittest.main()
