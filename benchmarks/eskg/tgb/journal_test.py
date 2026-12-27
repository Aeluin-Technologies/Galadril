"""Cross-check a retired and reintroduced occurrence via the ESKG journal."""

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from eskg.tgb.journal import verify

PROGRAM = Path(sys.argv.pop(1)).absolute()


class JournalTest(unittest.TestCase):
    def test_duplicates_and_withdrawals_survive_a_partition_boundary(
        self,
    ) -> None:
        with TemporaryDirectory() as work:
            folder = Path(work)
            data = [(13, i, 8, 2, 1) for i in range(1, 4097)]
            data.extend([(13, 4097, 9, 3, 0), (14, 4098, 8, 1, 2)])
            source = folder / "events"
            np.asarray(data, dtype=">u8").tofile(source)
            verify(
                PROGRAM,
                source,
                len(data),
                {9: [data[4096]], 8: data[:4096] + data[-1:]},
                1,
            )

    def test_incomplete_stream_and_corrupt_ordinal_are_refused(self) -> None:
        with TemporaryDirectory() as work:
            source = Path(work) / "events"
            for row in [(1, 2, 3, 4), (1, 2, 3, 4, 5)]:
                np.asarray(row, dtype=">u8").tofile(source)
                with self.assertRaises(ValueError):
                    verify(PROGRAM, source, 1, {3: [(1, 1, 3, 4, 5)]}, 1)


if __name__ == "__main__":
    unittest.main()
