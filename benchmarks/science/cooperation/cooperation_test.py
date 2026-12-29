"""Require real verified peers before any split can be graded."""

import unittest
from dataclasses import replace

from science.allocation.generator import generate
from science.cooperation.factorial import ARMS
from science.cooperation.linker import decide, prepare
from science.cooperation.projection import Projected
from science.registers.flat import train_flat
from science.registers.provider import train


class CooperationTest(unittest.TestCase):
    def test_blind_full_roster(self) -> None:
        trial = generate(b"public development tests only!!!", "development", 7)
        data = Projected.blind(trial.visible)
        controls = train_flat()
        model = train()
        first = prepare(data)
        altered = replace(trial.visible, responses=(0.0,) * 24)
        second = prepare(Projected.blind(altered))
        self.assertEqual(first, second)
        self.assertEqual(first.rosters["AGE"], first.rosters["matched"])
        left = decide(first, model, controls)
        right = decide(second, model, controls)
        self.assertEqual(left.evidence, right.evidence)
        self.assertEqual(left.scores, right.scores)
        self.assertTrue(set(ARMS).issubset(left.scores))
        self.assertEqual(left.scores["AGE"], left.scores["matched"])
        for arm in ARMS:
            self.assertEqual(len(left.scores[arm]), 24)
            self.assertTrue(all(0 <= p <= 1 for p in left.scores[arm]))


if __name__ == "__main__":
    unittest.main()
