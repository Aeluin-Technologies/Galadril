"""Discover both judicial contexts without the administrative distribution."""

import os
import unittest
from unittest.mock import patch

from galadril_plugin_runtime import PluginRegistry


class JudicialContextsTest(unittest.TestCase):
    def test_scoped_reviewers_and_legacy_aliases(self) -> None:
        with patch.dict(
            os.environ,
            {"GALADRIL_PLUGIN_ALLOWLIST": "law,contentieux_judiciaire"},
        ):
            registry = PluginRegistry.discover()
        catalog = registry.catalog
        skills = {skill.capability.id: skill for skill in registry.skills()}
        expected = {
            "contentieux_judiciaire.skill.judiciaire",
            "contentieux_judiciaire.skill.penal",
        }
        self.assertEqual(set(skills), expected)
        self.assertEqual(registry.document_templates(), [])
        self.assertEqual(registry.registered_mcp_capabilities(), ())
        with self.assertRaises(ValueError):
            catalog.resolve_execution_context("administratif")
        for branch in ("judiciaire", "penal"):
            context = catalog.resolve_execution_context(branch)
            self.assertEqual(context.id, f"contentieux_judiciaire.{branch}")
            self.assertEqual(context.privacy, "pseudonymized")
            self.assertEqual(
                catalog.resolve_execution_context(f"law.{branch}"), context
            )
            identifier = f"contentieux_judiciaire.skill.{branch}"
            self.assertEqual(
                {
                    item.id
                    for item in catalog.capabilities
                    if catalog.execution_allowed(item.id, context.id)
                },
                {identifier},
            )
            self.assertTrue(skills[identifier].instructions.strip())
            profile = skills[identifier].capability.execution_profile
            self.assertEqual(profile.isolation, "sealed")
            self.assertFalse(catalog.execution_allowed(identifier, None))
            self.assertFalse(
                catalog.execution_allowed(
                    identifier,
                    "recours_contentieux_administratif.administratif",
                )
            )


if __name__ == "__main__":
    unittest.main()
