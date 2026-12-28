"""Incomplete worker evidence may never produce a successful timing report."""

import unittest
from io import StringIO

from eskg.reasoning.measure import summarize


class ReportTest(unittest.TestCase):
    def test_duplicates_unknown_seeds_and_incomplete_batches_fail(self) -> None:
        header = "seed,operation,reference_verify_ns,revise_ns\n"
        for rows in (
            "",
            "0,correct,1,1\n",
            "0,correct,1,1\n0,correct,1,1\n",
            "10000,insert,5,4\n",
            "42,insert,10,-1\n",
        ):
            with self.assertRaises(ValueError):
                summarize(StringIO(header + rows))


if __name__ == "__main__":
    unittest.main()
