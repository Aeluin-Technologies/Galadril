"""Partition boundaries must preserve full RDF commitments and bytes."""

import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from eskg.gtfs.control import rebuild
from eskg.gtfs.materialize import Rule
from eskg.gtfs.partition import ShapeFiles, checked_graph
from eskg.gtfs.seed import Tables


class PartitionTest(unittest.TestCase):
    def test_interleaved_shape_points_and_shared_joins(self) -> None:
        maps = (
            Rule(
                "SHAPES",
                "urn:s:{shape_id}",
                "<urn:p>",
                constant="<urn:S>",
                map_id="s",
            ),
            Rule(
                "SHAPES",
                "urn:s:{shape_id}",
                "<urn:q>",
                target="p",
                child="shape_id",
                parent="shape_id",
                map_id="s",
            ),
            Rule(
                "SHAPES",
                "urn:p:{shape_id}-{seq}",
                "<urn:v>",
                reference="seq",
                map_id="p",
            ),
            Rule(
                "TRIPS",
                "urn:t:{trip_id}",
                "<urn:r>",
                target="s",
                child="shape_id",
                parent="shape_id",
            ),
        )
        with TemporaryDirectory() as work:
            for n in (1, 3, 10):
                full: Tables = {
                    "TRIPS": [{"trip_id": "1", "shape_id": "1"}],
                    "SHAPES": [],
                }
                with ShapeFiles(Path(work), n) as parts:
                    for j in range(100):
                        key, seq = str(j % 11), str(j % 5)
                        parts.add({"shape_id": key, "seq": seq})
                        if key != "2":
                            full["SHAPES"].append({"shape_id": key, "seq": seq})
                compact: Tables = {
                    **full,
                    "SHAPES": [
                        {"shape_id": str(i)} for i in range(11) if i != 2
                    ],
                }
                want, got = BytesIO(), BytesIO()
                self.assertEqual(
                    checked_graph(compact, maps, parts, got),
                    rebuild(full, maps, want),
                )
                self.assertEqual(got.getvalue(), want.getvalue())
                parts.cleanup()


if __name__ == "__main__":
    unittest.main()
