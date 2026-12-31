"""Protect the versioned schema projection for non-Python consumers."""

import unittest
from collections.abc import Sequence
from pathlib import Path

from galadril_plugin_sdk import PluginManifest
from galadril_plugin_sdk.frontend import FrontendDescriptor
from pydantic import JsonValue, TypeAdapter, ValidationError


class ManifestProjection(unittest.TestCase):
    def test_study_preserves_period_alignment(self) -> None:
        """Check malformed vectors at the same admission point as the manifest."""
        title = {"fr": "Pluie", "en": "Rain"}
        study = dict.fromkeys(
            (
                "title",
                "context",
                "assumptions",
                "uncertainty",
                "source",
                "unit",
            ),
            title,
        )

        def parse(values: Sequence[object]) -> FrontendDescriptor:
            run = {"id": "dry", "name": title, "note": title, "values": values}
            entry = {
                "id": "station",
                "title": "Station",
                "kind": "page",
                "studies": [
                    {
                        **study,
                        "id": "weather",
                        "periods": ["A", "B"],
                        "runs": [run],
                    }
                ],
            }
            return FrontendDescriptor.model_validate(
                {
                    "version": 1,
                    "entries": [entry],
                    "permission": "view",
                    "actions": [],
                }
            )

        parse([1, 0.5])
        for bad in (
            [],
            [0],
            [1, None],
            [1, True],
            [1, float("inf")],
            [1, 2, 3],
        ):
            with self.assertRaises(ValidationError):
                parse(bad)

    def test_reviewed_projection_matches_the_sdk(self) -> None:
        path = Path(__file__).with_name("manifest-v1.schema.json")
        schema = TypeAdapter(dict[str, JsonValue]).validate_json(
            path.read_bytes()
        )
        self.assertEqual(schema, PluginManifest.model_json_schema())


if __name__ == "__main__":
    unittest.main()
