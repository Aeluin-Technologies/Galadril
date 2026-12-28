"""An initial load alone is never a complete LDBC workload."""

import unittest
from pathlib import PurePosixPath

from eskg.snb.manifest import SHA256, Workload, archives, checked_name


class InventoryTest(unittest.TestCase):
    def test_choose_an_independent_worker_volume_for_large_inputs(self) -> None:
        from eskg.snb.manifest import scratch

        self.assertEqual(scratch({"workspace": 4, "worker": 20}, 12), "worker")
        with self.assertRaises(ValueError):
            scratch({"workspace": 4}, 12)

    def test_scales_and_roles_are_distinct(self) -> None:
        files: set[str] = set()
        for scale in (1, 10):
            for workload, expected in (
                (Workload.INTERACTIVE, {"initial", "updates", "parameters"}),
                (Workload.BI, {"batch", "factors"}),
            ):
                release = archives(workload, scale)
                self.assertEqual(set(release), expected)
                for name in release.values():
                    self.assertIn(f"sf{scale}", name)
                    self.assertNotIn(name, files)
                    files.add(name)
        self.assertEqual(len(files), 10)
        self.assertEqual(set(SHA256), files)
        for digest in SHA256.values():
            self.assertRegex(digest, r"^[0-9a-f]{64}$")
        with self.assertRaises(ValueError):
            archives(Workload.BI, 0)

    def test_only_unique_regular_members_are_counted(self) -> None:
        seen: set[PurePosixPath] = set()
        checked_name("./static/place.csv", seen)
        for path in ("", ".", "/a", "../a", "a/../b", "static/place.csv"):
            with self.assertRaises(ValueError):
                checked_name(path, seen)


if __name__ == "__main__":
    unittest.main()
