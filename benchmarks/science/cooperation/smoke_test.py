"""The public integration check must never create a second observation."""

import sys
import unittest
from dataclasses import replace
from unittest.mock import patch

from science.allocation.generator import generate
from science.cooperation.seal import Block
from science.cooperation.smoke import main, public_block, summarize
from science.cooperation.statistics.quality import Record

_EXPECTED = (
    "A",
    "AG",
    "AE",
    "AL",
    "AGE",
    "AGL",
    "AEL",
    "AGEL",
    "matched",
    "challenge",
    "challengeL",
    "exact",
)


class SmokeTest(unittest.TestCase):
    def setUp(self) -> None:
        ties = (0.5,) * 24
        self.block: Block = Block(
            "b" * 64,
            "c" * 64,
            "d" * 64,
            False,
            dict.fromkeys(_EXPECTED, ties),
            {},
            {},
        )
        self.row: dict[str, Record] = dict.fromkeys(
            _EXPECTED, Record(0.0, (0, 1) * 12, None, ties, "unresolved", 1.0)
        )

    def test_cli_cannot_extend_the_roster(self) -> None:
        with (
            patch.object(sys, "argv", ["smoke", "2"]),
            self.assertRaises(ValueError),
        ):
            main()

    def test_refusals_are_retained_without_inventing_scores(self) -> None:
        scores = self.block.scores.copy()
        del scores["AL"]
        refused = replace(
            self.block, scores=scores, refusals={"AL": "provider_error"}
        )
        self.row["AL"] = replace(
            self.row["AL"], scores=None, status="provider_error"
        )
        values = summarize((refused,), [self.row])
        self.assertEqual(values["AL"]["statuses"], {"provider_error": 1})
        self.assertEqual(values["AL"]["missing_scores"], 24)
        self.assertEqual(values["AL"]["all_loss"], 1.0)

    def test_exact_frozen_public_coordinate(self) -> None:
        only = generate(b"public development tests only!!!", "development", 0)
        self.assertEqual(public_block(), (only,))

    def test_singleton_descriptive_arms_preserve_abstentions(self) -> None:
        values = summarize((self.block,), [self.row])
        self.assertEqual(tuple(values), _EXPECTED)
        for arm in values.values():
            self.assertEqual(arm["environments"], 1)
            self.assertEqual(arm["scored"], 24)
            self.assertEqual(arm["statuses"], {"unresolved": 1})
            self.assertEqual(arm["all_loss"], 1.0)

    def test_reject_duplicate_missing_or_unbound_results(self) -> None:
        with self.assertRaises(ValueError):
            summarize((self.block, self.block), [self.row, self.row])
        with self.assertRaises(ValueError):
            summarize((self.block,), [])
        for name in _EXPECTED:
            partial = self.row.copy()
            del partial[name]
            with self.assertRaises(ValueError):
                summarize((self.block,), [partial])
            partial[name] = replace(self.row[name], scores=(0.0,) * 24)
            with self.assertRaises(ValueError):
                summarize((self.block,), [partial])


if __name__ == "__main__":
    unittest.main()
