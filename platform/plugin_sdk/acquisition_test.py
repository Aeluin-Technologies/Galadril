"""Compatibility checks for inert acquisition descriptors."""

from hashlib import sha256
from pathlib import Path
from unittest import TestCase, main

from galadril_plugin_sdk import PluginManifest
from galadril_plugin_sdk.snapshot import SnapshotApp
from pydantic import ValidationError

FIXTURE = Path(__file__).parent / "examples/acquisition/plugin.json"


class AcquisitionTest(TestCase):
    """Check optional declarations against a complete SDK manifest."""

    def test_round_trip(self) -> None:
        manifest = PluginManifest.model_validate_json(FIXTURE.read_bytes())
        (source,) = manifest.acquisition_sources
        self.assertEqual(source.id, "sample_feed")
        self.assertEqual(
            manifest,
            PluginManifest.model_validate_json(manifest.model_dump_json()),
        )

    def test_legacy_manifest_stays_sparse(self) -> None:
        manifest = PluginManifest.model_validate_json(
            '{"id":"sample","version":"1.0.0","capabilities":[],"bindings":{}}'
        )
        self.assertNotIn("acquisition_sources", manifest.model_dump())

    def test_inert_only(self) -> None:
        text = FIXTURE.read_text(encoding="utf-8")
        for value in ("sample_reader", "sample_feed", "kafka-source", "kafka"):
            for bad in ("http://host", "${body}", "a?b", "A", "a" * 64):
                with (
                    self.subTest(value=value, bad=bad),
                    self.assertRaises(ValidationError),
                ):
                    PluginManifest.model_validate_json(text.replace(value, bad))

    def test_inventory_and_artifact_limits(self) -> None:
        manifest = PluginManifest.model_validate_json(FIXTURE.read_bytes())
        (source,) = manifest.acquisition_sources
        data = manifest.model_dump()
        for field, value in (
            ("digest", "a" * 63),
            ("digest", "F" * 64),
            ("title", "<script>"),
            ("endpoint", "https://host"),
            ("password", "forbidden"),
        ):
            item = {**source.model_dump(), field: value}
            with self.subTest(field=field), self.assertRaises(ValidationError):
                PluginManifest.model_validate(
                    {**data, "acquisition_sources": [item]}
                )
        with self.assertRaises(ValidationError):
            PluginManifest.model_validate(
                {**data, "acquisition_sources": [source, source]}
            )
        entries = [
            {**source.model_dump(), "id": f"feed_{index}"}
            for index in range(33)
        ]
        with self.assertRaises(ValidationError):
            PluginManifest.model_validate(
                {**data, "acquisition_sources": entries}
            )


class SnapshotTest(TestCase):
    """Check exact transport bytes, immutable pins and credential separation."""

    def test_authenticated_reads(self) -> None:
        token = "x" * 48
        data = bytes(range(256))
        app = SnapshotApp(data, sha256(data).hexdigest(), token)
        request = {
            "REQUEST_METHOD": "GET",
            "PATH_INFO": "/snapshot",
            "QUERY_STRING": "",
            "HTTP_AUTHORIZATION": "Bearer " + token,
        }
        replies: list[tuple[str, dict[str, str]]] = []

        def start(status: str, headers: list[tuple[str, str]]) -> None:
            replies.append((status, dict(headers)))

        for _ in range(2):
            self.assertEqual(app(request, start), (data,))
            status, headers = replies.pop()
            self.assertEqual(status, "200 OK")
            self.assertEqual(headers["Content-Length"], "256")
            self.assertEqual(headers["Cache-Control"], "no-store")
        for field, altered in (
            ("HTTP_AUTHORIZATION", ""),
            ("HTTP_AUTHORIZATION", "Bearer " + "y" * 48),
            ("HTTP_AUTHORIZATION", "Bearer é"),
            ("REQUEST_METHOD", "POST"),
            ("PATH_INFO", "/other"),
            ("QUERY_STRING", "url=https://other"),
        ):
            with self.subTest(field=field):
                self.assertEqual(app({**request, field: altered}, start), ())
                self.assertEqual(replies.pop()[0], "403 Forbidden")
        self.assertNotIn(token, repr(app))

    def test_bounds_and_integrity(self) -> None:
        token = "x" * 48
        for size in (0, 1, 8192, 8_388_608, 8_388_609):
            data = bytes(size)
            digest = sha256(data).hexdigest()
            with self.subTest(size=size):
                if size in (1, 8192, 8_388_608):
                    SnapshotApp(data, digest, token)
                else:
                    with self.assertRaises(ValueError):
                        SnapshotApp(data, digest, token)
                with self.assertRaises(ValueError):
                    SnapshotApp(data, "0" * 64, token)
                with self.assertRaises(ValueError):
                    SnapshotApp(data, digest, "short")


if __name__ == "__main__":
    main()
