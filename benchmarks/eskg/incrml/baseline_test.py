"""Deterministic controls for release custody and ordered history replay."""

import hashlib
import io
import json
import tarfile
import unittest
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from eskg.incrml.catalog import SERIES
from eskg.incrml.inventory import inspect_archive
from eskg.incrml.probe import structure
from eskg.incrml.replay import Change, apply_changes, compare, ordered


class BaselineTest(unittest.TestCase):
    """Preserve repeated snapshots and exact predecessor semantics."""

    def test_probe_omits_values(self) -> None:
        result = structure(b'{"members":[{"station":"hidden"}]}')
        self.assertIn("members[].station", result)
        self.assertNotIn("hidden", str(result))

    def test_probe_omits_board_identifiers(self) -> None:
        result = structure(
            b'<rssverkeersdata><rss_bord id="secret"><inDienst>1</inDienst></rss_bord></rssverkeersdata>'
        )
        self.assertIn("rss_bord@id", result)
        self.assertNotIn("secret", str(result))

    def test_project_incomplete_json_schema_only(self) -> None:
        result = structure(
            b'{"features":[{"id":"hidden","properties":{"temperature":'
        )
        self.assertIn("json:temperature", result)
        self.assertNotIn("hidden", str(result))

    def test_discovery_refuses_truncated_results_archive(self) -> None:
        from eskg.incrml.prefix import preview

        with io.BytesIO() as data:
            with tarfile.open(fileobj=data, mode="w:xz") as archive:
                member = tarfile.TarInfo("KMI-CHANGE/results/output.zip")
                member.size = 1024
                archive.addfile(member, io.BytesIO(b"x" * member.size))
            with self.assertRaises(ValueError):
                preview(data.getvalue())

    def test_nonoverlapping_ranges(self) -> None:
        from eskg.incrml.ranges import intervals

        for size in range(1, 150):
            parts = intervals(size, 17)
            self.assertEqual(
                list(range(size)),
                [i for start, end in parts for i in range(start, end)],
            )

    def test_discover_alias_before_large_result(self) -> None:
        from eskg.incrml.prefix import layout

        with io.BytesIO() as data:
            with tarfile.open(fileobj=data, mode="w:xz") as archive:
                member = tarfile.TarInfo("alternate-root/results/output.zip")
                member.size = 7
                archive.addfile(member, io.BytesIO(b"private"))
            result = layout(data.getvalue())
            self.assertEqual(result, ["alternate-root/results/output.zip"])

    def test_release(self) -> None:
        selected = [s for s in SERIES if not s.prefix.startswith("GTFS")]
        self.assertEqual(len(selected), 4)
        self.assertEqual(sum(s.count for s in selected), 30_352)
        vvc = next(item for item in selected if item.prefix == "VVC")
        self.assertEqual(vvc.count, 28_761)

    def test_version_schedule(self) -> None:
        self.assertEqual(ordered([1, 2, 3], 3), (1, 2, 3))
        for bad in ([1, 1, 3], [3, 2, 1], [1, 3], [1, 2, 4], []):
            with self.assertRaises(ValueError):
                ordered(bad, 3)

    def test_delta_reconstructs_every_subset(self) -> None:
        keys = (b"A", b"B", b"C")
        states = [
            {
                key: value
                for key, value in zip(keys, labels, strict=True)
                if value
            }
            for labels in product((b"", b"1", b"2"), repeat=3)
        ]
        for left, right in product(states, repeat=2):
            events = compare(left, right)
            self.assertEqual(
                len(events), sum(left.get(k) != right.get(k) for k in keys)
            )
            reconstructed = dict(left)
            apply_changes(reconstructed, events)
            self.assertEqual(reconstructed, right)
            self.assertEqual(compare(right, right), ())

    def test_stale_batch_is_atomic(self) -> None:
        current = {b"A": b"1"}
        for changes in (
            (Change(b"B", None, b"2"), Change(b"A", b"3", None)),
            (Change(b"A", b"1", b"2"), Change(b"A", b"1", None)),
        ):
            with self.assertRaises(ValueError):
                apply_changes(current, changes)
            self.assertEqual(current, {b"A": b"1"})

    def test_inventory_hashes_complete_member(self) -> None:
        with TemporaryDirectory() as root:
            path = Path(root) / "fixture.tar.xz"
            manifest = path.with_suffix(".jsonl")
            body = b"id,bikes\n" + b"hidden,3\n" * 250
            with tarfile.open(path, "w:xz") as archive:
                info = tarfile.TarInfo("data/0.csv")
                info.size = len(body)
                archive.addfile(info, io.BytesIO(body))
            inventory = inspect_archive(path, manifest)
            self.assertEqual(inventory.headers, {"0.csv": "id,bikes"})
            self.assertEqual(
                manifest.read_text(encoding="utf-8").strip(),
                json.dumps(
                    {
                        "member": "data/0.csv",
                        "size": len(body),
                        "sha256": hashlib.sha256(body).hexdigest(),
                    },
                    sort_keys=True,
                ),
            )

    def test_unsafe_archive(self) -> None:
        for name in ("../out", "/absolute", "archive/../escape"):
            with TemporaryDirectory() as root:
                path = Path(root) / "fixture.tar.xz"
                with tarfile.open(path, "w:xz") as archive:
                    info = tarfile.TarInfo(name)
                    info.size = 1
                    archive.addfile(info, io.BytesIO(b"x"))
                with self.assertRaises(ValueError):
                    inspect_archive(path)


if __name__ == "__main__":
    unittest.main()
