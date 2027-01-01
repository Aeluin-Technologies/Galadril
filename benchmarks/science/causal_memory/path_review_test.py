"""Characterize the exact three-probe comparison before any private grading."""

import unittest
from unittest.mock import patch

from science.causal_memory.path_review import seal
from science.causal_memory.path_score import combine


class ReviewTest(unittest.TestCase):
    """The sealed questions must allow a private reader to score without planning."""

    def test_chain_and_gap(self) -> None:
        table, _, _ = seal()
        # A weakly connected x -> z -> y -> w. The prediction is empty.
        graph = (1 << 2) | (1 << 9) | (1 << 7)
        plans = b"0\tempty\t-1\t0\n1\tok\t0\t1\n"
        labels = f"0\t{graph}\n1\t{graph}\n".encode()
        report = combine(plans, table, labels)
        self.assertEqual(len(report.paths.splitlines()), 12)
        self.assertEqual(
            report.paths.splitlines()[0],
            f"1\t0\t{graph}\t0\t1\t1\t0\t-1\t1\t1\t-1\t3".encode(),
        )
        self.assertEqual(report.counts["empty"], 1)
        self.assertGreater(report.counts["adaptive"], report.counts["fixed"])
        for bad in (
            labels[:2],
            labels + labels,
            labels.replace(b"1\t", b"2\t"),
        ):
            with self.assertRaises(ValueError):
                combine(plans, table, bad)

    def test_delivery_gap_is_not_absence(self) -> None:
        with patch(
            "science.causal_memory.path_review.read_journal", return_value=b""
        ):
            with self.assertRaises(ValueError):
                seal()


if __name__ == "__main__":
    unittest.main()
