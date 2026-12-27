"""Acquisition must never publish an incomplete or misdirected fixture."""

import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from eskg.download import fetch, publisher_client

URL = "https://zenodo.org/records/10171157/files/example"
BODY = b"example"


class DownloadTest(unittest.TestCase):
    def test_publisher_can_identify_the_benchmark_client(self) -> None:
        with publisher_client() as client:
            self.assertTrue(
                client.headers["User-Agent"].startswith("Galadril-ESKG/")
            )

    def test_pinned_mongo_archive_requires_the_exact_publisher(self) -> None:
        with (
            TemporaryDirectory() as directory,
            patch(
                "eskg.download.publisher_client",
                return_value=httpx.Client(
                    transport=httpx.MockTransport(
                        lambda _: httpx.Response(200, content=BODY)
                    )
                ),
            ),
        ):
            target = Path(directory) / "mongo"
            digest = hashlib.sha256(BODY).hexdigest()
            self.assertEqual(
                fetch(
                    "https://fastdl.mongodb.org/linux/archive.tgz",
                    target,
                    max_bytes=7,
                    sha256=digest,
                ),
                digest,
            )

    def test_exact_capture_and_rejection(self) -> None:
        digest = hashlib.sha256(BODY).hexdigest()
        with (
            TemporaryDirectory() as directory,
            patch(
                "eskg.download.publisher_client",
                side_effect=lambda: httpx.Client(
                    transport=httpx.MockTransport(
                        lambda _: httpx.Response(200, content=BODY)
                    )
                ),
            ),
        ):
            target = Path(directory) / "fixture"
            for limit, length, expected in (
                (6, None, digest),
                (7, 6, digest),
                (8, 8, digest),
                (7, 7, "0" * 64),
            ):
                with self.assertRaises(ValueError):
                    fetch(
                        URL,
                        target,
                        max_bytes=limit,
                        size=length,
                        sha256=expected,
                    )
                self.assertEqual(list(target.parent.iterdir()), [])
            self.assertEqual(
                fetch(URL, target, max_bytes=7, size=7, sha256=digest),
                digest,
            )
            self.assertEqual(target.read_bytes(), BODY)

    def test_redirect_must_remain_in_the_public_inventory(self) -> None:
        visited: list[str] = []

        def redirect(request: httpx.Request) -> httpx.Response:
            visited.append(request.url.host)
            return httpx.Response(
                302, headers={"Location": "https://invalid.invalid/"}
            )

        with (
            TemporaryDirectory() as directory,
            patch(
                "eskg.download.publisher_client",
                side_effect=lambda: httpx.Client(
                    transport=httpx.MockTransport(redirect)
                ),
            ),
        ):
            target = Path(directory) / "fixture"
            for invalid in (
                "http://zenodo.org/a",
                "https://zenodo.org:8080/a",
                "https://user@zenodo.org/a",
                "https://zenodo.org.invalid/a",
                "https://fastdl.mongodb.org.invalid/a",
                URL,
            ):
                with self.assertRaises(ValueError):
                    fetch(invalid, target, max_bytes=8)
            self.assertEqual(visited, ["zenodo.org"])
            self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
