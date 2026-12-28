"""Tests for whole-file control output and independent comparison."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from eskg.graphalytics.worker import Profile, run


class WorkerTest(unittest.TestCase):
    def test_round_trip_and_reference_mismatch(self) -> None:
        with TemporaryDirectory() as work:
            folder = Path(work)
            (folder / "test.v").write_text("1\n2\n3\n")
            (folder / "test.e").write_text("1 2 4.5\n")
            reference = folder / "test-SSSP"
            reference.write_text("1 0\n2 4.5\n3 Infinity\n")
            profile = Profile("test", 3, 1, True, True, {"sssp": 1})
            run(profile, folder)
            reference.write_text("1 0\n2 4.5\n3 5\n")
            with self.assertRaises(ValueError):
                run(profile, folder)

    def test_missing_weighted_input(self) -> None:
        with self.assertRaises(ValueError):
            Profile("test", 3, 1, True, False, {"sssp": 1})


if __name__ == "__main__":
    unittest.main()
