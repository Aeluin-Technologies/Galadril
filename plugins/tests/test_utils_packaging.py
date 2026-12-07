"""Official email capabilities must be available without importing clients."""

import unittest
from os import environ
from pathlib import Path
from unittest.mock import patch

from galadril_plugins import PluginRegistry
from pydantic import JsonValue, TypeAdapter

from plugins.tests.json_assertions import json_at


def _fields(record: JsonValue) -> dict[str, JsonValue]:
    fields = json_at(record, "fields")
    assert isinstance(fields, list)
    indexed = {json_at(field, "name", expected=str): field for field in fields}
    assert len(indexed) == len(fields)
    return indexed


class Packaging(unittest.TestCase):
    def test_email_schema_preserves_native_routing_metadata(self) -> None:
        resource = (
            Path(__file__).resolve().parents[2] / "schemas/avro/email.avsc"
        )
        schema = TypeAdapter(JsonValue).validate_json(resource.read_bytes())
        fields = _fields(schema)
        self.assertEqual(json_at(fields["content"], "type"), "string")
        self.assertEqual(
            json_at(fields["authz"], "type"),
            ["null", "com.galadril.auth.Authz"],
        )
        self.assertIsNone(json_at(fields["authz"], "default"))

        metadata = _fields(json_at(fields["metadata"], "type"))
        self.assertEqual(json_at(metadata["reference"], "type"), "string")
        self.assertEqual(json_at(metadata["reference"], "default"), "")
        self.assertTrue(
            {"account_id", "sender", "subject", "date", "attachments"}.issubset(
                metadata
            )
        )
        attachment_fields = _fields(
            json_at(metadata["attachments"], "type", "items")
        )
        for field in ("source_key", "source_sha256"):
            self.assertEqual(
                json_at(attachment_fields[field], "type"), ["null", "string"]
            )
            self.assertIsNone(json_at(attachment_fields[field], "default"))

    def test_official_email_service_and_skill_are_discovered(self) -> None:
        registry = PluginRegistry.discover()
        skill = next(
            item
            for item in registry.catalog.capabilities
            if item.id == "utils.skill.email"
        )
        self.assertIn("utils.mcp.email", skill.compatibility.requires)
        self.assertIn(
            "utils.input.email",
            {item.id for item in registry.catalog.capabilities},
        )
        self.assertIn(
            "utils.skill.email",
            {item.capability.id for item in registry.skills()},
        )
        self.assertIn(("utils", "email"), registry.services())

    def test_operator_can_exclude_email_inventory(self) -> None:
        with patch.dict(environ, {"GALADRIL_PLUGIN_ALLOWLIST": "law"}):
            registry = PluginRegistry.discover()

        self.assertNotIn(("utils", "email"), registry.services())
        self.assertNotIn(
            "utils.input.email",
            {item.id for item in registry.catalog.capabilities},
        )
        with self.assertRaisesRegex(ValueError, "Unknown plugin service"):
            registry.service("utils", "email")


if __name__ == "__main__":
    unittest.main()
