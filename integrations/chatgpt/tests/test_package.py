"""Validate the independently packaged Galadril MCP client archive."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from galadril_chatgpt.package_plugin import CLIENT_ROOT, package_plugin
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
                patch(
                    "galadril_chatgpt.package_plugin.CLIENT_ROOT",
                    root,
                ),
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
                        "Use your Galadril workspace",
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

    def test_portable_plugin_only_bundles_generic_skills(self) -> None:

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
                self.assertEqual(
                    _json_at(
                        config, "extensions", "com.openai", "auth", "baseScopes"
                    ),
                    ["workspace:use"],
                )
                self.assertEqual(
                    set(plugin.namelist()),
                    {
                        "plugin.json",
                        "mcp.json",
                        "assets/galadril.png",
                        "skills/galadril-workspace/SKILL.md",
                        "skills/galadril-latex/SKILL.md",
                        "skills/galadril-latex/agents/openai.yaml",
                        "skills/galadril-latex/references/compilation.md",
                    },
                )
                self.assertIn(
                    b"tools/list",
                    plugin.read("skills/galadril-workspace/SKILL.md"),
                )

    def test_repeatable_bundles_use_the_same_client_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "bundle.zip"
            package_plugin(output)
            original = output.read_bytes()
            package_plugin(output)
            self.assertEqual(output.read_bytes(), original)
            with ZipFile(output) as hosted:
                shared = {
                    path: hosted.read(path)
                    for path in hosted.namelist()
                    if path.startswith(("assets/", "skills/"))
                    or path == "mcp.json"
                }
            package_plugin(output, chatgpt_app_id=None)
            with ZipFile(output) as portable:
                self.assertEqual(
                    {path: portable.read(path) for path in shared}, shared
                )

    def test_unapproved_initial_scopes_cannot_enter_either_archive(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "bundle.zip"
            config = _JSON_OBJECT.validate_json(
                (CLIENT_ROOT / "mcp.json").read_bytes()
            )
            auth = _json_object_at(
                config,
                "mcpServers",
                "galadril",
                "extensions",
                "com.openai",
                "auth",
            )
            auth["baseScopes"] = ["workspace:use", "documents:write"]
            (root / "mcp.json").write_text(json.dumps(config), encoding="utf-8")
            (root / "plugin.json").write_bytes(
                (CLIENT_ROOT / "plugin.json").read_bytes()
            )
            with patch("galadril_chatgpt.package_plugin.CLIENT_ROOT", root):
                for app in ("asdk_app_example", None):
                    with (
                        self.subTest(app=app),
                        self.assertRaisesRegex(ValueError, "OAuth"),
                    ):
                        package_plugin(output, chatgpt_app_id=app)
                    self.assertFalse(output.exists())

    def test_invalid_app_id_refused_before_any_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "bundle.zip"
            for value in ("", "asdk_app_", "asdk_app_bad/path"):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    package_plugin(output, chatgpt_app_id=value)
                self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
