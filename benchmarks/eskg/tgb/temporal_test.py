"""Independent temporal, multiplicity and durable restart contracts."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from eskg.tgb.temporal import Index, Probe, apply, changes, connect, retrieve


class TemporalTest(unittest.TestCase):
    def test_exact_cuts_changes_and_restart(self) -> None:
        source = np.array(
            [
                (10, 1, 1, 2, 7),
                (10, 2, 1, 2, 7),
                (11, 3, 1, 3, 8),
                (12, 4, 1, 3, 9),
                (12, 5, 2, 4, 7),
            ],
            dtype=">u8",
        )
        with TemporaryDirectory() as work:
            folder = Path(work)
            index = Index.build(source, folder)
            batch = changes(source, [0])
            probe = Probe(1, 10, 11, (7, 8))
            with connect(folder) as db:
                original = retrieve(index, db, probe, 5)
                self.assertEqual(
                    original,
                    [(10, 1, 1, 2, 7), (10, 2, 1, 2, 7), (11, 3, 1, 3, 8)],
                )
                for step in batch:
                    apply(db, step)
                self.assertEqual(
                    retrieve(index, db, probe, 8),
                    [original[0], original[1], (10, 6, 1, 2, 7), original[2]],
                )
                self.assertEqual(
                    retrieve(index, db, probe, 12),
                    [original[1], (10, 6, 1, 2, 7), original[2]],
                )
                self.assertEqual(
                    retrieve(index, db, probe, 16),
                    retrieve(index, db, probe, 8),
                )
                self.assertEqual(
                    retrieve(index, db, probe, 20),
                    retrieve(index, db, probe, 12),
                )
                self.assertEqual(
                    retrieve(index, db, Probe(1, 9, 9, ()), 20),
                    [(9, 1, 1, 2, 7)],
                )
                self.assertEqual(
                    retrieve(index, db, Probe(3, 10, 12, ()), 20), []
                )
                with self.assertRaises(ValueError):
                    apply(db, batch[-1])
            reopened = Index.open(source, folder)
            with connect(folder) as db:
                self.assertEqual(retrieve(reopened, db, probe, 5), original)
                self.assertEqual(
                    retrieve(reopened, db, probe, 19),
                    retrieve(reopened, db, probe, 16),
                )
                self.assertEqual(
                    retrieve(reopened, db, probe, 20),
                    retrieve(reopened, db, probe, 12),
                )

    def test_regression_and_incomplete_batches_fail(self) -> None:
        source = np.array([(1, 1, 1, 2, 3), (2, 2, 2, 3, 4)], dtype=">u8")
        with TemporaryDirectory() as work, connect(Path(work)) as db:
            batch = changes(source, [0, 1])
            with self.assertRaises(ValueError):
                apply(db, batch[1])
            with self.assertRaises(ValueError):
                apply(db, batch[0][:1] + batch[0][:1])
            apply(db, batch[0])
            with self.assertRaises(ValueError):
                apply(db, batch[1][:1])
            apply(db, batch[1])


if __name__ == "__main__":
    unittest.main()
