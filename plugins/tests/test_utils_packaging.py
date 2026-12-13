"""Official email capabilities must be available without importing clients."""

import unittest
from importlib.resources import files
from os import environ
from pathlib import Path
from unittest.mock import patch

from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_sdk import PluginManifest
from pydantic import JsonValue, TypeAdapter

from plugins.tests.json_assertions import json_at


def _fields(record: JsonValue) -> dict[str, JsonValue]:
    fields = json_at(record, "fields")
    assert isinstance(fields, list)
    indexed = {json_at(field, "name", expected=str): field for field in fields}
    assert len(indexed) == len(fields)
    return indexed


class Packaging(unittest.TestCase):
    def test_packaged_frontend_uses_the_declarative_contract(self) -> None:
        manifest_path = files("galadril_plugins.utils").joinpath("plugin.json")
        manifest = PluginManifest.model_validate_json(
            manifest_path.read_bytes()
        )

        frontend = manifest.frontend["utils.input.email"]
        (settings,) = tuple(
            entry
            for entry in frontend.entries
            if entry.route == "/settings/email"
        )
        self.assertEqual(settings.kind, "settings")
        self.assertIn("resource_options", frontend.actions)
        self.assertTrue(
            any(entry.has_credentials for entry in frontend.entries)
        )

    def test_communications_pages_bind_only_declared_resources(self) -> None:
        manifest = PluginManifest.model_validate_json(
            files("galadril_plugins.utils").joinpath("plugin.json").read_bytes()
        )
        frontend = manifest.frontend["utils.input.email"]
        context = frontend.business_context
        if context is None:
            self.fail("An approved mailbox workspace is required")
        self.assertEqual(context.ontology_id, "communication.mail")
        self.assertTrue(context.documents)
        pages = {
            entry.id: entry.route
            for entry in frontend.entries
            if entry.kind == "page"
        }
        self.assertEqual(pages["message"], "/extensions/utils/messages")
        self.assertEqual(pages["attachment"], "/extensions/utils/attachments")
        self.assertEqual(set(pages), {name.lower() for name in context.roots})
        self.assertIn("MessageInReplyTo", context.relations)
        (credential,) = context.vault
        self.assertEqual(credential.slot, "mailbox_credential")
        self.assertEqual(credential.kind, "credential")
        self.assertEqual(
            set(credential.purposes),
            {"create", "update", "rotate", "service_use", "revoke", "delete"},
        )

    def test_email_schema_preserves_native_routing_metadata(self) -> None:
        resource = (
            Path(__file__).resolve().parents[2]
            / "plugins/utils/src/galadril_plugins/utils/email.avsc"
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

    def test_catalog_limits_mail_to_collection_and_isolated_proposals(
        self,
    ) -> None:
        registry = PluginRegistry.discover()
        utils = [
            cap
            for cap in registry.catalog.capabilities
            if cap.plugin_id == "utils"
        ]
        proposals = {
            "utils.algorithm.message_observation",
            "utils.algorithm.attachment_observation",
        }
        self.assertEqual(
            {cap.id for cap in utils}, {"utils.input.email", *proposals}
        )
        for capability in utils:
            if capability.id in proposals:
                self.assertEqual(capability.step_type, "algorithm")
                registry.proposal_contract(capability.id, "1.1.0")
            else:
                self.assertEqual(capability.step_type, "source")
        self.assertFalse(
            any(
                skill.capability.plugin_id == "utils"
                for skill in registry.skills()
            )
        )
        self.assertFalse(
            any(
                cap.plugin_id == "utils"
                for cap in registry.registered_mcp_capabilities()
            )
        )
        self.assertFalse(
            any(cap.plugin_id == "utils" for cap, _ in registry.toolsets())
        )
        self.assertEqual(
            [entry for entry in registry.services() if entry[0] == "utils"],
            [("utils", "email")],
        )

    def test_deferred_email_capabilities_cannot_be_authorized_by_new_publications(
        self,
    ) -> None:
        registry = PluginRegistry.discover()
        for capability, kind in (
            ("utils.algorithm.email", "algorithm"),
            ("utils.algorithm.observe_mail", "algorithm"),
            ("utils.algorithm.email_context", "algorithm"),
            ("utils.algorithm.decide_reply", "algorithm"),
            ("utils.algorithm.compose_reply", "algorithm"),
            ("utils.output.reply", "sink"),
        ):
            with (
                self.subTest(capability=capability),
                self.assertRaisesRegex(
                    ValueError, "Unknown pipeline capability"
                ),
            ):
                registry.validate_pipeline(
                    {
                        "name": "Mail",
                        "sources": [],
                        "pipeline": [
                            {
                                "step": "deferred",
                                "type": kind,
                                "capability_id": capability,
                                "capability_version": "1.0.0",
                            }
                        ],
                    }
                )
        with self.assertRaisesRegex(ValueError, "Unknown pipeline capability"):
            registry.proposal_contract("utils.algorithm.observe_mail", "1.0.0")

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
