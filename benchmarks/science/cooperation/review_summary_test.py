"""Fixed controls for custodial profile, interval and interaction summaries."""

import json
import unittest
from dataclasses import replace
from math import nan, sqrt

from pydantic import TypeAdapter
from science.cooperation.review_summary import summarize
from science.cooperation.seal import NAMES
from science.cooperation.statistics.quality import Record

_Y = (-0.5, 0.5, 0.5, 1.5)
_BASE = Record(1.0, (0, 0, 1, 1), 1.0, (0.0, 0.0, 1.0, 1.0), "ok", 0.0)
_REVERSE = replace(_BASE, estimate=-1.0, scores=(1.0, 1.0, 0.0, 0.0), loss=1.0)
_TIE = replace(
    _BASE, estimate=None, scores=(0.5,) * 4, status="unresolved", loss=1.0
)
_TABLE = TypeAdapter(dict[str, object])


def _arms(*rows: Record) -> dict[str, list[Record]]:
    return {
        name: list(rows) for name in (*NAMES, "selective", "flat_fallback")
    }


def _read(result: dict[str, object], *keys: str) -> object:
    value: object = result
    for key in keys:
        value = _TABLE.validate_python(value, strict=True)[key]
    return value


class SummaryTest(unittest.TestCase):
    def test_interactions_and_singleton_profiles(self) -> None:
        """Only the fully enabled cell improves in the first environment."""
        arms = _arms(_REVERSE, _BASE)
        arms["AGEL"] = [_BASE, _BASE]
        arms["selective"] = [_BASE, _REVERSE]
        arms["AL"] = [_REVERSE, _REVERSE]
        result = summarize(arms, ("stable", "stale"), (_Y, _Y))
        json.dumps(result, allow_nan=False)
        self.assertEqual(_read(result, "profiles", "stable", "loss_gain"), 1.0)
        self.assertEqual(_read(result, "profiles", "stale", "loss_gain"), -1.0)
        self.assertEqual(_read(result, "profiles", "stable", "harmed"), 0)
        self.assertEqual(_read(result, "profiles", "stale", "harmed"), 1)
        self.assertEqual(
            _read(result, "profiles", "stale", "initially_correct"), 1
        )
        self.assertEqual(
            _read(result, "profiles", "ambiguous", "environments"), 0
        )
        self.assertIsNone(_read(result, "profiles", "ambiguous", "loss_gain"))
        self.assertEqual(_read(result, "factorial", "full"), 0.5)
        self.assertEqual(_read(result, "factorial", "G"), 0.25)
        self.assertEqual(_read(result, "factorial", "L"), 0.0)
        self.assertEqual(_read(result, "factorial", "GEL"), 0.0)
        self.assertEqual(_read(result, "comparisons", "A", "loss_gain"), 0.0)

    def test_welch_uses_predicted_groups_and_preserves_noncoverage(
        self,
    ) -> None:
        """A reversed allocation misses the true effect at low variance."""
        narrow = (0.0, 0.02, 1.0, 1.02)
        arms = _arms(_BASE, _REVERSE)
        result = summarize(arms, ("comparable", "near_exact"), (_Y, narrow))
        metrics = _TABLE.validate_python(_read(result, "welch", "A"))
        self.assertEqual(metrics["eligible"], 2)
        self.assertEqual(metrics["available"], 2)
        self.assertEqual(metrics["covered"], 1)
        self.assertEqual(metrics["conditional_coverage"], 0.5)
        self.assertAlmostEqual(
            TypeAdapter(float).validate_python(metrics["mean_width"]),
            4.3026527297 * (sqrt(0.5) + sqrt(0.0002)),
            places=8,
        )

    def test_one_constant_arm_and_a_failed_fit(self) -> None:
        """Welch has one degree of freedom when one of two pairs is fixed."""
        failed = replace(_BASE, estimate=nan, status="invalid", loss=1.0)
        y = (-1.0, 1.0, 1.0, 1.0)
        result = summarize(_arms(_BASE, failed), ("stable", "stale"), (y, y))
        metrics = _TABLE.validate_python(_read(result, "welch", "A"))
        self.assertEqual(metrics["available"], 1)
        self.assertEqual(metrics["unavailable"], {"unanswered": 1})
        self.assertAlmostEqual(
            TypeAdapter(float).validate_python(metrics["mean_width"]),
            2.0 * 12.7062047364,
            places=8,
        )

    def test_unsupported_intervals_are_never_counted_as_misses(self) -> None:
        rows = [
            _TIE,
            replace(_TIE, scores=None, status="provider_error"),
            replace(_TIE, scores=(0.0,) * 4, status="no_overlap"),
            replace(
                _BASE,
                scores=(0.0, 0.0, 0.0, 1.0),
                estimate=2.0,
                loss=1.0,
            ),
            _BASE,
        ]
        arms = _arms(*rows)
        result = summarize(
            arms,
            ("ambiguous",) * 5,
            (_Y, _Y, _Y, (0.0, 0.0, 0.0, 2.0), (0.0, 0.0, 1.0, 1.0)),
        )
        metrics = _TABLE.validate_python(_read(result, "welch", "A"))
        self.assertEqual(metrics["eligible"], 5)
        self.assertEqual(metrics["available"], 0)
        self.assertEqual(metrics["covered"], 0)
        self.assertIsNone(metrics["conditional_coverage"])
        self.assertIsNone(metrics["mean_width"])
        self.assertEqual(
            metrics["unavailable"],
            {
                "ties": 1,
                "missing_scores": 1,
                "no_overlap": 1,
                "singleton": 1,
                "zero_variance": 1,
            },
        )

    def test_fallback_and_mismatches(self) -> None:
        arms = _arms(_BASE, _BASE)
        arms["challenge"] = [_TIE, _REVERSE]
        profiles = ("stable", "stable")
        with self.assertRaises(ValueError):
            summarize(arms, profiles, (_Y, _Y))
        arms["flat_fallback"] = [_BASE, _REVERSE]
        result = summarize(arms, profiles, (_Y, _Y))
        self.assertEqual(
            _read(result, "arms", "flat_fallback", "all_loss"), 0.5
        )
        for changed in (
            {**arms, "unexpected": [_BASE, _BASE]},
            {key: value for key, value in arms.items() if key != "exact"},
            {
                **arms,
                "flat_fallback": [replace(_BASE, status="wrong"), _REVERSE],
            },
            {**arms, "flat_fallback": [_TIE, _REVERSE]},
            {**arms, "AG": [replace(_BASE, scores=None), _BASE]},
            {**arms, "AG": [replace(_BASE, scores=_TIE.scores), _BASE]},
            {**arms, "AG": [replace(_BASE, scores=_REVERSE.scores), _BASE]},
        ):
            with self.assertRaises(ValueError):
                summarize(changed, profiles, (_Y, _Y))
        for groups, outcomes in (
            (profiles[:1], (_Y, _Y)),
            (("unknown", "stable"), (_Y, _Y)),
            (profiles, (_Y,)),
            (profiles, (_Y, _Y[:-1])),
            (profiles, (_Y, (nan,) * 4)),
        ):
            with self.assertRaises(ValueError):
                summarize(arms, groups, outcomes)


if __name__ == "__main__":
    unittest.main()
