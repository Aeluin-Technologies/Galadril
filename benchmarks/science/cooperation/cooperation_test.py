"""Require real verified peers before any split can be graded."""

import unittest
from dataclasses import replace
from hashlib import sha256

from pydantic import TypeAdapter
from science.allocation.generator import generate
from science.cooperation.factorial import ARMS
from science.cooperation.linker import decide, prepare
from science.cooperation.projection import Projected
from science.cooperation.replay_gate import Inspector
from science.cooperation.seal import Block
from science.registers.flat import Flat, train_flat
from science.registers.provider import train
from science.registers.triad_reader import Evidence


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

        surface = TypeAdapter(Flat).dump_json(controls)
        inspected = Inspector.refit(model.artifact, surface)
        receipt = TypeAdapter(dict[str, tuple[Evidence, ...]]).dump_json(
            left.evidence
        )
        block = Block(
            sha256(TypeAdapter(Projected).dump_json(data)).hexdigest(),
            first.roles,
            first.mandate.receipt,
            first.rosters["challenge"] != first.rosters["AGE"],
            left.scores,
            left.refusals,
            left.cost_ns,
        )
        inspected.inspect(data, block, receipt, left.wires)
        with self.assertRaises(ValueError):
            Inspector.refit(model.artifact + b" ", surface)
        for arm in ("AGEL", "exact", "A", "challengeL"):
            scores = {**left.scores, arm: (0.25,) * 24}
            with self.assertRaises(ValueError):
                inspected.inspect(
                    data, replace(block, scores=scores), receipt, left.wires
                )
        for substituted in (
            replace(block, mandate="0" * 64),
            replace(block, history="0" * 64),
            replace(block, challenged=not block.challenged),
            replace(block, source="0" * 64),
        ):
            with self.assertRaises(ValueError):
                inspected.inspect(data, substituted, receipt, left.wires)
        with self.assertRaises(ValueError):
            inspected.inspect(data, block, receipt + b" ", left.wires)
        with self.assertRaises(ValueError):
            inspected.inspect(
                data,
                block,
                receipt,
                {**left.wires, "AL": left.wires["AL"][:-1]},
            )
        with self.assertRaises(ValueError):
            inspected.inspect(data, block, receipt, {})
        refused = replace(
            block,
            scores={k: v for k, v in block.scores.items() if k != "exact"},
            refusals={"exact": "provider_error"},
        )
        with self.assertRaises(ValueError):
            inspected.inspect(data, refused, receipt, left.wires)


if __name__ == "__main__":
    unittest.main()
