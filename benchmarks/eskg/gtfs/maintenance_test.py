"""Incremental snapshots must preserve all bytes and immutable segments."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from eskg.gtfs.maintenance import compare, snapshot
from eskg.gtfs.materialize import Data, Rule
from eskg.gtfs.partition import ShapeFiles


class MaintenanceTest(unittest.TestCase):
    def test_all_points_of_retired_shape_removed(self) -> None:
        maps = (
            Rule(
                "SHAPES", "urn:s:{shape_id}-{seq}", "<urn:p>", reference="seq"
            ),
        )
        with TemporaryDirectory() as work:
            root = Path(work)
            with ShapeFiles(root, 3) as parts:
                for key in ("A", "B"):
                    for seq in ("1", "2"):
                        parts.add({"shape_id": key, "seq": seq})
            base: Data = {"SHAPES": [{"shape_id": "A"}, {"shape_id": "B"}]}
            after: Data = {"SHAPES": [{"shape_id": "A"}]}
            expected: Data = {
                "SHAPES": [
                    {"shape_id": "A", "seq": "1"},
                    {"shape_id": "A", "seq": "2"},
                ]
            }
            first = snapshot(root / "before", maps, base, parts=parts)
            candidate = snapshot(
                root / "after", maps, after, prior=(base, first), parts=parts
            )
            compare(candidate, snapshot(root / "direct", maps, expected))

    def test_only_affected_rules_replace_segments(self) -> None:
        maps = (
            Rule("A", "urn:a:{key}", "<urn:p>", reference="label"),
            Rule(
                "B",
                "urn:b:{id}",
                "<urn:q>",
                target="A",
                child="id",
                parent="id",
            ),
            Rule("C", "urn:c:{id}", "<urn:k>", reference="id"),
        )
        base: Data = {
            "A": [{"id": "1", "key": "a", "label": "A"}],
            "B": [{"id": "1"}],
            "C": [{"id": "1"}],
        }
        with TemporaryDirectory() as work:
            root = Path(work)
            first = snapshot(root / "base", maps, base)
            for i, rows in enumerate(
                (base["A"], [], [{"id": "1", "key": "z", "label": "Z"}])
            ):
                after: Data = {**base, "A": rows}
                result = snapshot(
                    root / f"inc{i}", maps, after, prior=(base, first)
                )
                full = snapshot(root / f"full{i}", maps, after)
                compare(result, full)
                self.assertEqual(result.writes, 0 if i == 0 else 2)
                self.assertEqual(result.files[2], first.files[2])
                full.files[0].write_bytes(b"damaged")
                with self.assertRaises(ValueError):
                    compare(result, full)


if __name__ == "__main__":
    unittest.main()
