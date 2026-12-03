"""Bundle preparation never extracts paths or publishes unverified resources."""

from __future__ import annotations

import fcntl
import gzip
import hashlib
import io
import json
import struct
import tarfile
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from infrastructure.dev.galadril_dev.tex_bundle import (
    SOURCE_SHA256,
    BundleError,
    BundleResult,
    cached,
    pack,
)


def archive(entries: list[tuple[str, bytes]]) -> bytes:
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as bundle:
        for name, content in entries:
            metadata = tarfile.TarInfo(name)
            metadata.size = len(content)
            bundle.addfile(metadata, io.BytesIO(content))
    return output.getvalue()


class BundleTest(unittest.TestCase):
    def test_cache_requires_typed_provenance(self) -> None:
        content = b"existing verified bundle"
        digest = hashlib.sha256(content).hexdigest()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "bundle.ttb").write_bytes(content)
            metadata = root / "provenance.json"
            provenance: dict[str, object] = {
                "sha256": digest,
                "files": 1,
                "source_sha256": SOURCE_SHA256,
            }
            metadata.write_text(json.dumps(provenance), encoding="utf-8")
            self.assertEqual(
                cached(root), BundleResult(digest, 1, SOURCE_SHA256)
            )

            for invalid_count in ("1", True, 0, -1):
                with self.subTest(files=invalid_count):
                    metadata.write_text(
                        json.dumps({**provenance, "files": invalid_count}),
                        encoding="utf-8",
                    )
                    with self.assertRaisesRegex(BundleError, "provenance"):
                        cached(root)

    def test_complete_resources_are_packed_deterministically_with_valid_hashes(
        self,
    ) -> None:
        source = archive(
            [
                ("article.cls", b"public class"),
                ("font.otf", b"public font"),
                ("nested/package.sty", b"public package"),
            ]
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = pack(
                io.BytesIO(source),
                root / "one",
                hashlib.sha256(source).hexdigest(),
            )
            second = pack(
                io.BytesIO(source),
                root / "two",
                hashlib.sha256(source).hexdigest(),
            )
            self.assertEqual(first.sha256, second.sha256)
            self.assertEqual(first.files, 3)
            content = (root / "one/bundle.ttb").read_bytes()
            self.assertEqual(hashlib.sha256(content).hexdigest(), first.sha256)
            header = struct.unpack("<14sIQII32sI", content[:70])
            self.assertEqual(header[0], b"tectonicbundle")
            self.assertEqual(header[1], 1)
            index = gzip.decompress(content[header[2] :])
            self.assertEqual(hashlib.sha256(index).digest(), header[5])
            self.assertIn(b"nested/package.sty", index)
            self.assertTrue((root / "one/bundle.sha256").is_file())
            self.assertFalse((root / "one/bundle.ttb.part").exists())

    def test_archive_directories_are_not_published_as_resources(self) -> None:
        source = io.BytesIO()
        with tarfile.open(fileobj=source, mode="w") as archive_stream:
            directory = tarfile.TarInfo("fonts")
            directory.type = tarfile.DIRTYPE
            archive_stream.addfile(directory)
            resource = tarfile.TarInfo("fonts/fixture.otf")
            content = b"public font"
            resource.size = len(content)
            archive_stream.addfile(resource, io.BytesIO(content))

        payload = source.getvalue()
        with tempfile.TemporaryDirectory() as temporary:
            result = pack(
                io.BytesIO(payload),
                Path(temporary),
                hashlib.sha256(payload).hexdigest(),
            )
            self.assertEqual(result.files, 1)

    def test_resource_count_limit_cleans_up_without_publishing(self) -> None:
        payload = archive([("first.cls", b"first"), ("second.cls", b"second")])
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with (
                patch(
                    "infrastructure.dev.galadril_dev.tex_bundle.MAX_FILES", 1
                ),
                self.assertRaisesRegex(
                    BundleError, "Public resource limits exceeded"
                ),
            ):
                pack(
                    io.BytesIO(payload),
                    root,
                    hashlib.sha256(payload).hexdigest(),
                )

            self.assertFalse((root / "bundle.ttb").exists())
            self.assertFalse((root / "bundle.ttb.part").exists())

    def test_source_digest_includes_bytes_after_the_tar_end_marker(
        self,
    ) -> None:
        tar_bytes = archive([("article.cls", b"public class")])
        padded = tar_bytes + bytes(64 * 1024)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaisesRegex(
                BundleError, "source checksum mismatch"
            ):
                pack(
                    io.BytesIO(padded),
                    root,
                    hashlib.sha256(tar_bytes).hexdigest(),
                )
            self.assertFalse((root / "bundle.ttb").exists())

            expected = hashlib.sha256(padded).hexdigest()
            result = pack(io.BytesIO(padded), root, expected)
            self.assertEqual(result.source_sha256, expected)

    def test_empty_distribution_cannot_publish_a_bundle(self) -> None:
        payload = archive([])
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaises(BundleError):
                pack(
                    io.BytesIO(payload),
                    root,
                    hashlib.sha256(payload).hexdigest(),
                )
            self.assertFalse((root / "bundle.ttb").exists())

    def test_wrong_source_digest_never_publishes_bundle(self) -> None:
        source = archive([("article.cls", b"public class")])
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaises(BundleError):
                pack(io.BytesIO(source), root, "0" * 64)
            self.assertFalse((root / "bundle.ttb").exists())
            self.assertFalse((root / "bundle.sha256").exists())

    def test_traversal_links_and_duplicate_files_are_rejected(self) -> None:
        for name in ("../escape", "/absolute", "line\nbreak"):
            with (
                self.subTest(name=name),
                tempfile.TemporaryDirectory() as temporary,
            ):
                source = archive([(name, b"invalid")])
                with self.assertRaises(BundleError):
                    pack(
                        io.BytesIO(source),
                        Path(temporary),
                        hashlib.sha256(source).hexdigest(),
                    )
        source = archive([("same.cls", b"first"), ("same.cls", b"second")])
        with (
            tempfile.TemporaryDirectory() as temporary,
            self.assertRaises(BundleError),
        ):
            pack(
                io.BytesIO(source),
                Path(temporary),
                hashlib.sha256(source).hexdigest(),
            )

    def test_cancelled_packer_leaves_while_another_writer_holds_the_lock(
        self,
    ) -> None:
        source = archive([("article.cls", b"public class")])
        stop = Event()
        attempting_lock = Event()
        flock = fcntl.flock

        def observe_lock(descriptor: int, operation: int) -> None:
            attempting_lock.set()
            flock(descriptor, operation)

        with (
            tempfile.TemporaryDirectory() as temporary,
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            root = Path(temporary)
            with (root / ".bundle.lock").open("a+b") as lock:
                flock(lock.fileno(), fcntl.LOCK_EX)
                with patch.object(fcntl, "flock", new=observe_lock):
                    preparation = executor.submit(
                        pack,
                        io.BytesIO(source),
                        root,
                        hashlib.sha256(source).hexdigest(),
                        stop=stop,
                    )
                    self.assertTrue(attempting_lock.wait(timeout=2))
                    stop.set()
                    with self.assertRaisesRegex(BundleError, "cancelled"):
                        preparation.result(timeout=2)

            self.assertFalse((root / "bundle.ttb").exists())

    def test_failed_refresh_preserves_existing_complete_bundle(self) -> None:
        source = archive([("article.cls", b"public class")])
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = pack(
                io.BytesIO(source), root, hashlib.sha256(source).hexdigest()
            )
            before = (root / "bundle.ttb").read_bytes()
            with self.assertRaises(BundleError):
                pack(io.BytesIO(source), root, "0" * 64)
            self.assertEqual((root / "bundle.ttb").read_bytes(), before)
            self.assertEqual(
                (root / "bundle.sha256").read_text().strip(), result.sha256
            )


if __name__ == "__main__":
    unittest.main()
