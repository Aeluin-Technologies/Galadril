"""Independent endpoint diagrams and exact identification challenges."""

import unittest
from fractions import Fraction

from science.cooperation.intake.equivalence import reference
from science.cooperation.intake.identification import challenges


class ControlTest(unittest.TestCase):
    def test_cpdag(self) -> None:
        """A collider at M compels M → R, a collider at R leaves P – M open."""
        first = reference("M", "pc")
        second = reference("R", "ges")
        self.assertEqual((first.members, second.members), (1, 2))
        self.assertEqual(
            first.matrix,
            ((0, 0, -1, 0), (0, 0, -1, 0), (1, 1, 0, -1), (0, 0, 1, 0)),
        )
        self.assertEqual(
            second.matrix,
            ((0, 0, -1, 0), (0, 0, 0, -1), (-1, 0, 0, -1), (0, 1, 1, 0)),
        )
        self.assertEqual(reference("M", "ges"), first)
        self.assertEqual(reference("R", "pc"), second)

    def test_pag(self) -> None:
        """Count all equivalent MAGs including valid undirected alternatives."""
        first = reference("M", "fci")
        second = reference("R", "fci")
        self.assertEqual((first.members, second.members), (4, 10))
        self.assertEqual(
            first.matrix,
            ((0, 0, 2, 0), (0, 0, 2, 0), (1, 1, 0, -1), (0, 0, 1, 0)),
        )
        self.assertEqual(
            second.matrix,
            ((0, 0, 2, 0), (0, 0, 0, 2), (2, 0, 0, 2), (0, 1, 1, 0)),
        )
        with self.assertRaises(ValueError):
            reference("P", "pc")

    def test_same_observations_distinct_effects(self) -> None:
        """Positive overlap alone cannot fill absent information."""
        selection, transport = challenges()
        for pair in (selection, transport):
            a, b = pair
            self.assertEqual(a.observed, b.observed)
            self.assertEqual(sum(a.observed), 1)
            self.assertTrue(all(x > 0 for x in a.observed))
            self.assertEqual(a.effect, 0)
        self.assertEqual(
            selection[0].observed,
            (
                Fraction(5, 16),
                Fraction(3, 16),
                Fraction(3, 16),
                Fraction(5, 16),
            ),
        )
        self.assertEqual(selection[1].effect, Fraction(1, 8))
        self.assertEqual(transport[1].effect, Fraction(1, 4))


if __name__ == "__main__":
    unittest.main()
