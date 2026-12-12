"""Start the shipped host without any installed business distribution."""

import os
import unittest
from importlib.util import find_spec
from unittest.mock import patch

from galadril_plugin_runtime import PluginRegistry


class CoreInventoryTest(unittest.TestCase):
    def test_empty_namespace_is_a_valid_deployment(self) -> None:
        self.assertIsNone(find_spec("galadril_plugins"))
        with patch.dict(os.environ, {"GALADRIL_PLUGIN_ALLOWLIST": "*"}):
            registry = PluginRegistry.discover()
        self.assertEqual(registry.services(), ())
        self.assertEqual(registry.catalog.capabilities, ())
        self.assertEqual(registry.skills(), ())
        self.assertEqual(registry.document_templates(), [])
        self.assertEqual(registry.ontology_packages(), [])

    def test_missing_required_installation_fails_closed(self) -> None:
        with (
            patch.dict(os.environ, {"GALADRIL_PLUGIN_ALLOWLIST": "absent"}),
            self.assertRaisesRegex(ValueError, "unavailable packages"),
        ):
            PluginRegistry.discover()


if __name__ == "__main__":
    unittest.main()
