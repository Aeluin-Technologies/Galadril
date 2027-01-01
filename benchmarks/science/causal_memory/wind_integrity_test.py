"""Test source fidelity separately from the statistical admission gate."""

import unittest

from science.causal_memory.wind_input import (
    Design,
    inspect_levels,
    observed_design,
)


class IntegrityTest(unittest.TestCase):
    """Keep exact binary32 readback separate from the frozen design."""

    def test_counts_one_missing_line_and_float_encoding(self) -> None:
        design = Design("load_out", "", 10_000, 3, 0.01, 1)
        self.assertEqual(
            inspect_levels(
                b"flag,load_out\n1,1\n0,0.009999999776482582\n", design
            ),
            (2, 1),
        )

    def test_sole_exception_does_not_release_other_designs(self) -> None:
        incomplete = Design("load_out", "", 10_000, 50, 0.01, 1)
        other = Design("load_in", "", 10_000, 50, 0.01, 1)
        observed = observed_design(incomplete)
        self.assertEqual(incomplete.count, 50)
        self.assertEqual(observed.count, 49)
        self.assertEqual(observed.low, incomplete.low)
        self.assertTrue(observed.readback)
        self.assertFalse(incomplete.readback)
        self.assertEqual(observed_design(other).count, 50)
        self.assertEqual(
            observed_design(
                Design("load_out", "mic", 10000, 200, 0.01, 1)
            ).count,
            200,
        )

    def test_rejects_neighbors_outside_exact_representation(self) -> None:
        design = Design("v_1", "", 0, 1, 1.1, 5)
        for level in (
            "1.100000023841857",
            "1.1000000238418581",
            "1.100000024",
            "5",
        ):
            with self.assertRaises(ValueError):
                inspect_levels(f"flag,v_1\n0,{level}\n".encode("ascii"), design)


if __name__ == "__main__":
    unittest.main()
