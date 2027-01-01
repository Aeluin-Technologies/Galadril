"""Independent small examples for the first-passage reader."""

import unittest

from science.causal_memory.wind_oracle import verify


class WindOracleTest(unittest.TestCase):
    """Check first-hit indexing, ties, mixtures and cyclic rotation."""

    def test_ties(self) -> None:
        """One occupied bin gives C(2n,n)/2**n, crossing at bet fifteen."""
        rows = ((0, (2.0,) * 11),) * 16
        verify(rows[:14], (0,), False, (None, None, None))
        verify(rows, (0,), False, (15, 15, 15))
        verify(rows, (0,), True, (16, 16, 16))
        with self.assertRaises(ArithmeticError):
            verify(rows, (0,), False, (16, 15, 15))
        with self.assertRaises(ArithmeticError):
            verify(rows, (0,), True, (16, None, 16))

    def test_alternating(self) -> None:
        """Only sensor zero separates labels into pure bins of sizes 1, a, b."""
        rows = tuple((i % 2, (float(i % 2),) + (0.0,) * 10) for i in range(23))
        verify(rows, (0,), False, (22, 19, 23))
        verify(rows, (10,), False, (22, 23, 19))
        verify(rows[:20], (0,), False, (None, 19, None))


if __name__ == "__main__":
    unittest.main()
