"""Validate the independently packaged Law MCP client archive."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from galadril_plugins.law.package_plugin import package_plugin
from pydantic import JsonValue, TypeAdapter

_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


def _json_at(value: JsonValue, *path: str | int) -> JsonValue:
    """Follow object keys and array indices in a decoded wire payload."""

    for step in path:
        if isinstance(step, str) and isinstance(value, dict):
            value = value[step]
        elif isinstance(step, int) and isinstance(value, list):
            value = value[step]
        else:
            raise AssertionError(f"Invalid JSON container at {path!r}")

    return value


def _json_object_at(value: JsonValue, *path: str | int) -> dict[str, JsonValue]:
    value = _json_at(value, *path)
    if not isinstance(value, dict):
        raise AssertionError(f"Expected a JSON object at {path!r}")
    return value


class ClientPackageTest(unittest.TestCase):
    def test_invalid_hosted_metadata_keeps_the_existing_archive(self) -> None:

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "galadril.zip"
            archive.write_bytes(b"existing package")
            (root / "plugin.json").write_text(
                '{"name":"galadril","version":"1","description":"Fixture",'
                '"author":{},"extensions":{"com.openai":{"interface":[]}}}',
                encoding="utf-8",
            )
            (root / "mcp.json").write_text(
                '{"mcpServers":{}}', encoding="utf-8"
            )

            with (
                patch("galadril_plugins.law.package_plugin.CLIENT_ROOT", root),
                self.assertRaisesRegex(ValueError, "interface.*object"),
            ):
                package_plugin(archive)

            self.assertEqual(archive.read_bytes(), b"existing package")

    def test_default_plugin_uses_galadril_app_and_english_label(self) -> None:

        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "galadril.zip"
            package_plugin(archive)
            with ZipFile(archive) as plugin:
                app = next(
                    iter(
                        _json_object_at(
                            _JSON_OBJECT.validate_json(
                                plugin.read(".app.json")
                            ),
                            "apps",
                        ).values()
                    )
                )
                self.assertEqual(
                    _json_at(app, "id"),
                    "asdk_app_6af5f40dc3208191b60534eb3ea28b75",
                )
                for name in ("plugin.json", ".codex-plugin/plugin.json"):
                    manifest = _JSON_OBJECT.validate_json(plugin.read(name))
                    plugin_metadata = (
                        manifest
                        if name.startswith(".")
                        else _json_at(manifest, "extensions", "com.openai")
                    )
                    interface = _json_at(plugin_metadata, "interface")
                    self.assertEqual(
                        _json_at(interface, "shortDescription"),
                        "Legal research and LaTeX documents",
                    )

    def test_chatgpt_bundle_keeps_both_manifests_and_hosted_app(self) -> None:

        suffix = "a" * 32
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "galadril.zip"
            package_plugin(archive, chatgpt_app_id=f"plugin_asdk_app_{suffix}")
            with ZipFile(archive) as plugin:
                self.assertEqual(
                    _JSON_OBJECT.validate_json(plugin.read(".app.json")),
                    {"apps": {f"dev-{suffix}": {"id": f"asdk_app_{suffix}"}}},
                )
                portable = _JSON_OBJECT.validate_json(
                    plugin.read("plugin.json")
                )
                native = _JSON_OBJECT.validate_json(
                    plugin.read(".codex-plugin/plugin.json")
                )
                self.assertEqual(
                    _json_at(portable, "extensions", "com.openai", "apps"),
                    "./.app.json",
                )
                self.assertEqual(native["apps"], "./.app.json")
                self.assertEqual(native["mcpServers"], "./.mcp.json")
                servers = _json_object_at(
                    _JSON_OBJECT.validate_json(plugin.read("mcp.json")),
                    "mcpServers",
                )
                self.assertEqual(
                    _JSON_OBJECT.validate_json(plugin.read(".mcp.json")),
                    {"mcpServers": servers},
                )
                server = servers["galadril"]
                self.assertEqual(
                    _json_at(
                        server, "extensions", "com.openai", "auth", "resource"
                    ),
                    _json_at(server, "url"),
                )

    def test_portable_plugin_bundles_both_legal_procedures(self) -> None:

        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "galadril.zip"
            package_plugin(archive, chatgpt_app_id=None)
            with ZipFile(archive) as plugin:
                self.assertIsNone(plugin.testzip())
                self.assertEqual(
                    _json_at(
                        _JSON_OBJECT.validate_json(plugin.read("plugin.json")),
                        "name",
                    ),
                    "galadril",
                )
                config = _json_at(
                    _JSON_OBJECT.validate_json(plugin.read("mcp.json")),
                    "mcpServers",
                    "galadril",
                )
                self.assertEqual(
                    _json_at(
                        config, "extensions", "com.openai", "auth", "type"
                    ),
                    "oauth",
                )
                for name, reference in (
                    ("recherche-jurisprudence", "procedures.md"),
                    ("recherche-normes", "traps.md"),
                ):
                    self.assertIn(f"skills/{name}/SKILL.md", plugin.namelist())
                    self.assertIn(
                        f"skills/{name}/references/{reference}",
                        plugin.namelist(),
                    )
                    skill = "skills/galadril-legal-research"
                    procedure = f"references/{name}/procedure.md"
                    self.assertIn(
                        procedure, plugin.read(f"{skill}/SKILL.md").decode()
                    )
                    self.assertEqual(
                        plugin.read(f"{skill}/{procedure}"),
                        plugin.read(f"skills/{name}/SKILL.md"),
                    )
                    self.assertEqual(
                        plugin.read(
                            f"{skill}/references/{name}/references/{reference}"
                        ),
                        plugin.read(f"skills/{name}/references/{reference}"),
                    )
                self.assertIn(
                    "licenses/librejustice/LICENSE.md", plugin.namelist()
                )


if __name__ == "__main__":
    unittest.main()
