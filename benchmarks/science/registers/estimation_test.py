"""Compare both provider paths on a closed register before opening evaluation."""

import unittest

from science.registers.estimation import fit


class EstimationTest(unittest.TestCase):
    def test_compare_to_independent_arithmetic_and_preserve_missingness(
        self,
    ) -> None:
        answers = (1.0, 2.0, 5.0, -4.0, 2.0, 1.0)
        report = fit((0, 1, 1, 0, 1, 0), answers)
        self.assertIsNotNone(report.amarth)
        self.assertIsNotNone(report.official)
        assert report.amarth is not None and report.official is not None
        self.assertAlmostEqual(report.amarth, 11 / 3)
        self.assertAlmostEqual(report.official, 11 / 3)
        refused = fit((1, 0, 1, 0, None, 1), answers)
        self.assertEqual(refused.status, "unresolved")
        self.assertEqual(refused.capped_loss, 1.0)
        self.assertEqual((refused.adapter_ns, refused.direct_ns), (0, 0))
        self.assertEqual(fit((0,) * 6, answers).status, "no_overlap")


if __name__ == "__main__":
    unittest.main()
