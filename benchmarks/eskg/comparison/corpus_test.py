"""A matching closure cannot excuse a missing alternative or empty row."""

import unittest
from io import StringIO

from eskg.comparison.corpus import Frame, compare, read, verify_digest


class CorpusTest(unittest.TestCase):
    def test_require_the_frozen_csv_digest(self) -> None:
        with self.assertRaises(ValueError):
            verify_digest("0" * 64)

    def test_diagnose_seed_in_step_major_order(self) -> None:
        with self.assertRaisesRegex(ValueError, "seed 1 step 7"):
            compare([Frame(0, 0, 0, 0, 0)] * 2, StringIO("0\t5\t0\n"), step=7)

    def test_require_groundings_and_empty_context(self) -> None:
        oracle = [Frame(2, 0, 2, 0, 128), Frame(0, 0, 0, 0, 0)]
        result = "0\t5\t0\n0\t0\t1\n0\t2\t7\n0\t3\t1\n1\t5\t0\n"
        compare(oracle, StringIO(result))
        for bad in (
            result.replace("0\t2\t7\n", ""),
            result.replace("1\t5\t0\n", ""),
            result + "0\t3\t1\n",
            result + "0\t0\t16\n",
            result + "-1\t5\t0\n",
        ):
            with self.assertRaises(ValueError):
                compare(oracle, StringIO(bad))

    def test_reject_incomplete_or_reordered_export(self) -> None:
        header = "seed,step,edge,opposed,reach,refuted,extensions\n"
        for row in ("", "1,1,1,1,1,1,1\n", "0,1,1,1,1,1,-1\n"):
            with self.assertRaises(ValueError):
                read(StringIO(header + row))


if __name__ == "__main__":
    unittest.main()
