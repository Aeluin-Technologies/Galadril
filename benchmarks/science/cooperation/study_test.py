"""Reject incomplete or substituted eight-arm decisions before inference."""

import unittest
from dataclasses import replace

from science.cooperation.factorial import ARMS
from science.cooperation.seal import NAMES, Block, read_blocks


class SealTest(unittest.TestCase):
    def test_exact_roster_or_refusal(self) -> None:
        block = Block(
            "b" * 64,
            "c" * 64,
            "d" * 64,
            False,
            {k: (0.0, 0.5, 1.0) * 8 for k in NAMES},
            {},
            {},
        )
        self.assertTrue(set(ARMS).issubset(block.scores))
        self.assertEqual(
            read_blocks(block.serialize(), (block.source,)), (block,)
        )
        scores = block.scores.copy()
        del scores["AL"]
        missing = replace(block, scores=scores)
        with self.assertRaises(ValueError):
            read_blocks(missing.serialize(), (block.source,))
        refused = replace(missing, refusals={"AL": "provider_error"})
        self.assertEqual(
            read_blocks(refused.serialize(), (block.source,)), (refused,)
        )
        with self.assertRaises(ValueError):
            read_blocks(
                replace(block, refusals=refused.refusals).serialize(),
                (block.source,),
            )
        with self.assertRaises(ValueError):
            read_blocks(block.serialize(), ("a" * 64,))
        with self.assertRaises(ValueError):
            read_blocks(block.serialize() * 2, (block.source,))
        with self.assertRaises(ValueError):
            read_blocks(
                replace(block, scores=dict.fromkeys(NAMES, (0.5,))).serialize(),
                (block.source,),
            )


if __name__ == "__main__":
    unittest.main()
