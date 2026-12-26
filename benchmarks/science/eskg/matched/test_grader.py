"""Synthetic safeguards for the prospective matched study."""

import unittest

from grader import Arm, Outcome, grade, interval, pilot, schedule


class Checks(unittest.TestCase):
    def test_schedule(self) -> None:
        self.assertEqual(len(set(pilot())), 8)
        self.assertEqual(set(schedule(5)), set(Arm))
        self.assertEqual(schedule(6), tuple(reversed(schedule(0))))

    def test_collapse(self) -> None:
        result = grade(
            Arm.DENSE,
            Outcome.OK,
            (0, 1, 2, 3, 4, 5),
            (0, 0, 1, 2, 3, 4),
            frozenset({4}),
            frozenset({5}),
        )
        self.assertEqual(
            (result.recall, result.joint, result.mrr, result.context),
            (1.0, 1.0, 0.2, 1.0),
        )

    def test_validation(self) -> None:
        for bad in ((-1,), (0, 0), (1,), (True,), ()):
            with self.assertRaises(ValueError):
                grade(
                    Arm.DENSE,
                    Outcome.OK,
                    bad,
                    (0,),
                    frozenset({0}),
                    frozenset(),
                )
        self.assertEqual(
            grade(
                Arm.DENSE,
                Outcome.TIMEOUT,
                (),
                (0,),
                frozenset({0}),
                frozenset(),
            ).recall,
            0.0,
        )

    def test_uncertainty(self) -> None:
        with self.assertRaises(ValueError):
            interval([0.0] * 469)


if __name__ == "__main__":
    unittest.main()
