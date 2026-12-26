"""Tests for causal contrast accuracy on known synthetic SCMs."""

from unittest import TestCase, main

from science.amarth_eval.effects import Point, effects


class EffectsTest(TestCase):
    def test_inappropriate_point_and_missed_estimand(self) -> None:
        score = effects(
            {"a": 2.0, "b": None, "c": 0.0},
            {"a": Point(1, 1, 2), "b": Point(0, -1, 1), "c": None},
        )
        self.assertEqual(
            (score.unsupported, score.missed, score.scored), (1, 1, 1)
        )
        self.assertEqual((score.bias, score.rmse, score.coverage), (-1, 1, 1))
        self.assertEqual(score.width, 1)
        with self.assertRaises(ValueError):
            Point(1, 2, 1)


if __name__ == "__main__":
    main()
