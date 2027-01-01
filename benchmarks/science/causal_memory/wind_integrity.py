"""Reproduce WIND-1 source refusal without running a single monitor."""

import unittest
from pathlib import Path

from science.causal_memory.wind_input import inspect_levels, inventory, load


class SourceAudit(unittest.TestCase):
    """Preserve the blocked protocol and the exact deviations from design."""

    def test_pinned_source_must_not_enter_wind_one(self) -> None:
        archive = Path("benchmarks/science/causal_memory/wind.zip").read_bytes()
        expected = found = rounded = affected = 0
        gaps: list[tuple[str, int, int]] = []
        for design, raw in inventory(archive):
            count, special = inspect_levels(raw, design)
            expected += design.count
            found += count
            rounded += special
            affected += int(special > 0)
            if count != design.count:
                gaps.append((design.stem, design.count, count))
        self.assertEqual(gaps, [("validate_load_out", 50, 49)])
        self.assertEqual(
            (expected, found, rounded, affected), (23450, 23449, 2343, 12)
        )
        with self.assertRaisesRegex(ValueError, "Invalid wind experiment"):
            load(archive)


if __name__ == "__main__":
    unittest.main()
