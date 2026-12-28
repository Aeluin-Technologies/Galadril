"""Compare verified native estimates with matched external point estimates."""

import unittest
from io import BytesIO
from pathlib import Path

from science.amarth_inference.comparison import Fixture, compare, expand, load


class ComparisonTest(unittest.TestCase):
    """Results include every prespecified cohort, including refused designs."""

    def test_only_read_the_supplied_bounded_stream(self) -> None:
        """A caller owns the input channel. Report parsing cannot select a path."""
        line = b"54,6,2,8,6,24,8,12,3,1,0.25\n"
        self.assertEqual(load(BytesIO(line))[0].estimate, 0.25)
        oversized = BytesIO(line * 200)
        with self.assertRaisesRegex(ValueError, "oversized"):
            load(oversized)
        self.assertEqual(oversized.tell(), 4097)

    def test_matched_estimates_and_refusals(self) -> None:
        """All three estimators must recover the same stratum-weighted mean."""
        with Path("benchmarks/science/amarth_inference/reports.csv").open(
            "rb"
        ) as stream:
            cases = load(stream)
        self.assertEqual(len(cases), 5)
        for case, truth in zip(
            cases, (0.25, 0.475, 0.025, -0.5, None), strict=True
        ):
            with self.subTest(case=case):
                estimates = compare(case)
                if truth is None:
                    self.assertIsNone(estimates)
                else:
                    if estimates is None:
                        self.fail("unexpected refusal")
                    for estimate in estimates:
                        self.assertAlmostEqual(estimate, truth, delta=1e-10)

    def test_reject_cohort_drift(self) -> None:
        """An empty arm must invalidate the native point before fitting."""
        with self.assertRaises(ValueError):
            compare(
                Fixture(
                    counts=(54, 6, 2, 8, 6, 24, 0, 0),
                    masses=(3, 1),
                    estimate=0.475,
                )
            )

    def test_malformed_and_oversized_vectors(self) -> None:
        """Neither invalid dimensions nor excessive expansion reach a fit."""
        for counts in ((1,) * 7, (1,) * 9, (-1,) * 8, (1000,) * 8):
            with self.subTest(counts=counts), self.assertRaises(ValueError):
                compare(Fixture(counts=counts, masses=(3, 1), estimate=0.25))

    def test_near_overlap_refuses_before_importing_external_estimators(
        self,
    ) -> None:
        """The lower support bound applies within each stratum."""
        from unittest.mock import patch

        with patch(
            "science.amarth_inference.comparison.import_module",
            side_effect=AssertionError,
        ):
            for counts in (
                (2, 2, 2, 2, 0, 1, 2, 2),
                (50, 50, 2, 2, 1, 1, 2, 2),
            ):
                self.assertIsNone(
                    compare(
                        Fixture(counts=counts, masses=(1, 1), estimate=None)
                    )
                )

    def test_expansion_preserves_multiplicity_and_order(self) -> None:
        """A timing harness must consume the same cells as both fits."""
        from collections import Counter
        from itertools import product

        case = Fixture(
            counts=(54, 6, 2, 8, 6, 24, 8, 12), masses=(3, 1), estimate=0.475
        )
        rows = expand(case)
        self.assertEqual(len(rows), 120)
        counts = Counter(rows)
        self.assertEqual(
            tuple(counts[a, w, y] for a, w, y in product((0, 1), repeat=3)),
            case.counts,
        )


if __name__ == "__main__":
    unittest.main()
