"""Small exhaustive oracles for the frozen projection of independent bookings."""

import unittest
from itertools import product
from math import prod
from random import Random

from science.registers.support import project


class SupportTest(unittest.TestCase):
    def test_exact_ranking_matches_exhaustive_assignment_enumeration(
        self,
    ) -> None:
        rng = Random(3795)
        for size in range(1, 11):
            counts = tuple(rng.randrange(2, 14) for _ in range(size))
            laws = tuple(
                (1 / 16, (n - 1) / 16, 1 / 16, 1 / 16, (14 - n) / 16)
                for n in counts
            )
            draws = tuple("".join(rng.choices("01234", k=128)) for _ in laws)
            report = project(laws, draws)
            masses = {
                sum(bit << i for i, bit in enumerate(bits)): prod(
                    n if b else 16 - n
                    for n, b in zip(counts, bits, strict=True)
                )
                for bits in product((0, 1), repeat=size)
            }
            order = sorted(masses, key=lambda m: (-masses[m], m))
            self.assertEqual(report.ranked.masks, tuple(order[:128]))
            k = len(report.sampled.masks)
            self.assertEqual(report.matched.masks, tuple(order[:k]))
            self.assertLessEqual(report.matched.omitted, report.sampled.omitted)
            for view in (report.sampled, report.matched, report.ranked):
                absent = set(masses).difference(view.masks)
                self.assertEqual(
                    view.omitted, sum(masses[m] for m in absent) / 16**size
                )

    def test_repeated_draws_retain_one_vector_with_its_true_model_mass(
        self,
    ) -> None:
        law = (0.25, 0.5, 0.125, 0.0625, 0.0625)
        report = project((law, law), ("01" * 64, "2344" * 32))
        self.assertEqual(report.sampled.masks, (1,))
        self.assertEqual(report.sampled.omitted, 13 / 16)
        self.assertEqual(report.matched.masks, (3,))
        self.assertEqual(report.matched.omitted, 7 / 16)
        self.assertEqual(report.ranked.omitted, 0.0)

    def test_tied_support_keeps_stable_integer_order(self) -> None:
        law = (0.25, 0.25, 0.25, 0.125, 0.125)
        report = project((law,) * 24, ("0" * 128,) * 24)
        self.assertEqual(report.ranked.masks, tuple(range(128)))
        self.assertEqual(report.ranked.omitted, 1 - 128 / 2**24)
        self.assertEqual(report.sampled.omitted, report.matched.omitted)

    def test_reject_incomplete_or_unregistered_laws(self) -> None:
        law = (0.25, 0.25, 0.25, 0.125, 0.125)
        for invalid in (
            law[:-1],
            (0.5,) * 5,
            (float("nan"), *law[1:]),
            (0.0, 0.5, *law[2:]),
        ):
            with self.assertRaises(ValueError):
                project((invalid,), ("0" * 128,))
        for draws in ((), ("0" * 127,), ("7" * 128,)):
            with self.assertRaises(ValueError):
                project((law,), draws)
        for size in (0, 25):
            with self.assertRaises(ValueError):
                project((law,) * size, ("0" * 128,) * size)


if __name__ == "__main__":
    unittest.main()
