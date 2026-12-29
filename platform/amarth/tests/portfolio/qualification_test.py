"""Frozen offline checks for discovery routing and acquisition decisions."""

import unittest

from allocation import check_allocations
from observations import check_observations
from votes import check_votes


class QualificationTest(unittest.TestCase):
    def test_equal_budgets(self) -> None:
        self.assertEqual(check_allocations(), 7560)

    def test_unsafe_votes(self) -> None:
        self.assertEqual(check_votes(), 12)

    def test_observation_cost_and_realized_challenge(self) -> None:
        self.assertEqual(check_observations(), 120)


if __name__ == "__main__":
    unittest.main()
