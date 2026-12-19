"""Vision rejects altered sources before native inference and never imports tenant code."""

import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from galadril_scientific_worker.model_actor import ArtifactSnapshot


class ArtifactTest(unittest.TestCase):
    def test_digest_covers_every_asset_and_rejects_replacement(self) -> None:
        with TemporaryDirectory() as work:
            root = Path(work)
            data = {"tokenizer.json": b"t", "onnx/model_quantized.onnx": b"w"}
            manifest = {
                name: hashlib.sha256(content).hexdigest()
                for name, content in data.items()
            }
            digest = hashlib.sha256(
                json.dumps(
                    manifest, separators=(",", ":"), sort_keys=True
                ).encode()
            ).hexdigest()
            for name, content in data.items():
                target = root / digest / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
            snapshot = ArtifactSnapshot.open(root, digest)
            snapshot.verify()
            (root / digest / "tokenizer.json").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                snapshot.verify()
            with self.assertRaises(ValueError):
                ArtifactSnapshot.open(root, digest)
            with self.assertRaises(ValueError):
                ArtifactSnapshot.open(root, "../escape")

    def test_symlinks_are_never_accepted(self) -> None:
        with TemporaryDirectory() as work:
            root = Path(work)
            (root / ("e" * 64)).symlink_to(root)
            with self.assertRaises(ValueError):
                ArtifactSnapshot.open(root, "e" * 64)


if __name__ == "__main__":
    unittest.main()
