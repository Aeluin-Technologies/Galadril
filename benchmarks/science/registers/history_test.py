"""Numerical controls for transport of a noisy observation law."""

import unittest
from itertools import product
from math import fsum, prod

from science.registers.history import adjust, rates

_STATES = ("000", "001", "010", "011", "012")


def _oracle(
    fields: tuple[int, ...], damage: tuple[float, ...]
) -> tuple[float, ...]:
    def likelihood(state: str) -> float:
        values: list[float] = []
        for i, (a, b) in enumerate(((0, 1), (0, 2), (1, 2))):
            for j, k in enumerate((8, 16, 32)):
                same = state[a] == state[b]
                copy = (1 - damage[i]) if same else 0
                agreement = copy + (1 - copy) / k
                values.append(agreement if fields[3 * i + j] else 1 - agreement)
        return prod(values)

    masses = tuple((2 if s == "000" else 1) * likelihood(s) for s in _STATES)
    return tuple(m / fsum(masses) for m in masses)


class HistoryTest(unittest.TestCase):
    def test_transport_matches_full_likelihood_for_every_pattern(self) -> None:
        baseline = (0.2, 0.2, 0.2)
        for bits in product((0, 1), repeat=9):
            original = _oracle(bits, baseline)
            self.assertEqual(adjust(original, bits, baseline), original)
            for changed in ((0.65, 0.2, 0.2), (0.02, 0.65, 0.99)):
                expected = _oracle(bits, changed)
                actual = adjust(original, bits, changed)
                for a, b in zip(actual, expected, strict=True):
                    self.assertAlmostEqual(a, b, delta=1e-12)

    def test_rates_depend_only_on_observed_mismatches(self) -> None:
        counts = ((48, 48, 48), (22, 20, 22), (0, 0, 0))
        left, middle, right = rates(counts)
        self.assertEqual(left, 0.01)
        self.assertAlmostEqual(middle, 160 / 133.5 - 1)
        self.assertEqual(right, 0.99)
        self.assertEqual(rates(counts[::-1]), (right, middle, left))

    def test_invalid_inputs_withhold_all_updates(self) -> None:
        law = (0.25, 0.25, 0.25, 0.125, 0.125)
        for value in (0.0, float("nan"), 1.0):
            with self.assertRaises(ValueError):
                adjust(law, (1,) * 9, (value, 0.2, 0.2))
        for bad in ((1,) * 8, (2,) * 9):
            with self.assertRaises(ValueError):
                adjust(law, bad, (0.2,) * 3)
        for bad_law in (law[:-1], (0.5,) * 5, (float("inf"), *law[1:])):
            with self.assertRaises(ValueError):
                adjust(bad_law, (1,) * 9, (0.4,) * 3)
        for bad_counts in (((1, 2, 3),), ((1, 2),) * 3, ((1, 2, 49),) * 3):
            with self.assertRaises(ValueError):
                rates(bad_counts)


if __name__ == "__main__":
    unittest.main()
