"""Protect the versioned schema projection for non-Python consumers."""

import unittest
from pathlib import Path

from galadril_plugin_sdk import PluginManifest
from pydantic import JsonValue, TypeAdapter


class ManifestProjection(unittest.TestCase):
    def test_reviewed_projection_matches_the_sdk(self) -> None:
        path = Path(__file__).with_name("manifest-v1.schema.json")
        schema = TypeAdapter(dict[str, JsonValue]).validate_json(
            path.read_bytes()
        )
        self.assertEqual(schema, PluginManifest.model_json_schema())


if __name__ == "__main__":
    unittest.main()
