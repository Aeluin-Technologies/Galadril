"""A transport projection cannot include evaluator data or cross splits."""

import unittest

from science.contracts import Observation
from science.pilot.release import segment


class PilotTest(unittest.TestCase):
    def test_exact_slice(self) -> None:
        rows = [Observation(i, str(i), (("x0", "2"),)) for i in range(3)]
        self.assertEqual(segment(iter(rows), 1, 2), tuple(rows[1:]))
        for offset, count in ((-1, 2), (1, 3), (0, 0), (0, 65537)):
            with self.assertRaises(ValueError):
                segment(iter(rows), offset, count)
        with self.assertRaises(ValueError):
            segment(iter(rows[1:]), 0, 2)


if __name__ == "__main__":
    unittest.main()
