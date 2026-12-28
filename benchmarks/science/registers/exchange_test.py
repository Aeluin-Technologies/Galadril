"""Challenge the real LI peer before opening any randomized cohort."""

import unittest
from dataclasses import replace

from science.registers.exchange import decode, transfer
from science.registers.provider import Score


class ExchangeTest(unittest.TestCase):
    def test_exact_pins_and_complete_stream_are_mandatory(self) -> None:
        scores = tuple(
            Score(f"{i:064x}", "c" * 64, p, i)
            for i, p in enumerate((0.07, 0.5, 0.92), start=1)
        )
        first = transfer(scores)
        self.assertEqual(transfer(scores).wire, first.wire)
        self.assertEqual(len(first.evidence), 3)
        for actual, expected in zip(first.evidence, scores, strict=True):
            self.assertAlmostEqual(actual.conditional, expected.probability)
            self.assertEqual(len(actual.draws), 128)
        a, b, c = scores
        for wrong in (
            scores[::-1],
            scores[:-1],
            (a, a, c),
            (a, replace(b, seed=3), c),
            (a, replace(b, model="f" * 64), c),
            (a, replace(b, probability=0.25), c),
        ):
            with self.assertRaises(ValueError):
                decode(wrong, first.wire)
        for body in (b"", first.wire[:-1], first.wire + b"x"):
            with self.assertRaises(ValueError):
                decode(scores, body)


if __name__ == "__main__":
    unittest.main()
