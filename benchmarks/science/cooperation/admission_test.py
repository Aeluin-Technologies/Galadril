"""Check that the pre-outcome diagnostic uses one intact selected roster."""

import unittest
from hashlib import sha256

from science.cooperation.admission import Screen, verify_laws


def _roster(n: int) -> tuple[tuple[int, ...], ...]:
    return tuple(tuple(int(9 * i + j < n) for j in range(9)) for i in range(24))


class AdmissionTest(unittest.TestCase):
    """No grade, second reading or incomplete panel can relax admission."""

    def test_decision_is_invariant_to_booking_order_and_position(self) -> None:
        for n in range(217):
            rows = _roster(n)
            permuted = tuple(tuple(reversed(r)) for r in reversed(rows))
            for fields in (rows, permuted):
                result = Screen.evaluate(fields)
                self.assertEqual(result.agreements, n)
                self.assertIs(result.passes, n >= 25)

    def test_does_not_pool_alternatives_or_accept_an_invalid_bit(self) -> None:
        left, right = _roster(24), _roster(216)
        self.assertFalse(Screen.evaluate(left).passes)
        self.assertTrue(Screen.evaluate(right).passes)
        for fields in (
            left + right,
            left[:-1],
            (left[0][:-1], *left[1:]),
            ((0,) * 10, *left[1:]),
            *((((bit,) + left[0][1:]), *left[1:]) for bit in (True, -1, 2)),
        ):
            with self.assertRaises(ValueError):
                _ = Screen.evaluate(fields)

    def test_invalid_cohort_and_substitution_fail_before_grading(self) -> None:
        for series in ("development", "validation", "replication", "test"):
            with self.assertRaises(ValueError):
                verify_laws(series, sha256(b"changed").hexdigest())


if __name__ == "__main__":
    unittest.main()
