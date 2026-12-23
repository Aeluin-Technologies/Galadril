"""Projection properties independent of dataset schemas."""

import csv
import io
import random
import unittest

from science.contracts import Artifact, Edge, Observation, csv_bytes


class ProjectionTest(unittest.TestCase):
    def test_roundtrip(self) -> None:
        """Preserve text precision, column order, blanks and delimiters."""
        rng = random.Random(10471)
        for width in range(1, 100):
            cells = tuple(
                (f"x{i}", rng.choice(("", "0.00100", "1,2", 'a"b', "é\n")))
                for i in range(width)
            )
            row = Observation(41, "0.000", cells)
            result = list(csv.reader(io.StringIO(csv_bytes([row]).decode())))
            self.assertEqual(result[0], ["index", "timestamp", *dict(cells)])
            self.assertEqual(result[1], ["41", "0.000", *dict(cells).values()])

    def test_schema_and_sequence(self) -> None:
        """Repeated channels, gaps and accidental labels are invalid."""
        for names in (("x0", "x0"), ("label",), ("x01",), ()):
            with self.assertRaises(ValueError):
                Observation(0, "0", tuple((n, "") for n in names))
        first = Observation(0, "0", (("x0", "0"),))
        for second in (
            first,
            Observation(2, "2", first.values),
            Observation(1, "1", (("x1", "3"),)),
        ):
            with self.assertRaises(ValueError):
                csv_bytes([first, second])
        with self.assertRaises(ValueError):
            Edge("x0", "x1", -1)
        with self.assertRaises(ValueError):
            Artifact("../truth", "https://example.org", "0" * 64, 5)


if __name__ == "__main__":
    unittest.main()
