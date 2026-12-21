"""Compatibility checks for inert acquisition descriptors."""

from pathlib import Path
from unittest import TestCase, main

from galadril_plugin_sdk import PluginManifest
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


if __name__ == "__main__":
    main()
