"""Verify the offline worker bundle's manifest boundary."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from worker_fixture import offline_bundle


class WorkerFixtureTest(unittest.TestCase):
    def test_invalid_digest_is_rejected_before_opening_content(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory)
            manifest = fixture / "manifest.json"
            manifest.write_text(
                '{"letter.cls":{"start":0,"length":10,"sha256":"invalid"}}',
                encoding="utf-8",
            )
            bundle = fixture / "bundle.ttb"

            with self.assertRaisesRegex(ValueError, "sha256"):
                offline_bundle(manifest, bundle)

            self.assertFalse(bundle.exists())

    def test_digest_verification_precedes_deterministic_packing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory)
            content = fixture / "content"
            content.mkdir()
            source = content / "letter.cls"
            expected = b"fixture TeX data"
            manifest = fixture / "manifest.json"
            manifest.write_text(
                json.dumps(
                    {
                        source.name: {
                            "start": 0,
                            "length": len(expected),
                            "sha256": hashlib.sha256(expected).hexdigest(),
                        }
                    }
                ),
                encoding="utf-8",
            )
            bundle = fixture / "bundle.ttb"
            source.write_bytes(b"unexpected data")

            with self.assertRaisesRegex(ValueError, "Fixture digest mismatch"):
                offline_bundle(manifest, bundle)

            self.assertFalse(bundle.exists())
            source.write_bytes(expected)
            offline_bundle(manifest, bundle)
            first = bundle.read_bytes()
            self.assertTrue(first.startswith(b"tectonicbundle"))
            offline_bundle(manifest, bundle)
            self.assertEqual(bundle.read_bytes(), first)


if __name__ == "__main__":
    unittest.main()
