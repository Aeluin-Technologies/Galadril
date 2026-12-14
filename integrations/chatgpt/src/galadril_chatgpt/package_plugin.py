"""Build a portable Galadril plugin archive from public MCP resources."""

import argparse
import json
import re
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from galadril_mcp_core.skills import SkillSource, skill_files, workspace_skill
from pydantic import JsonValue, TypeAdapter

CLIENT_ROOT = Path(__file__).with_name("client_plugin")
DEFAULT_CHATGPT_APP_ID = "plugin_asdk_app_6af5f40dc3208191b60534eb3ea28b75"
_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


def _object_field(
    document: dict[str, JsonValue], key: str
) -> dict[str, JsonValue]:
    value = document.get(key)
    if not isinstance(value, dict):
        raise ValueError(f"Plugin metadata field {key!r} must be a JSON object")
    return value


def _check_resource(mcp: dict[str, JsonValue]) -> None:
    servers = _object_field(mcp, "mcpServers")
    server = _object_field(servers, "galadril")
    extension = _object_field(_object_field(server, "extensions"), "com.openai")
    auth = _object_field(extension, "auth")
    if (
        set(servers) != {"galadril"}
        or server.get("type") != "streamable-http"
        or server.get("url") != "https://mcp.gravitalia.com/"
        or auth.get("resource") != server["url"]
        or auth.get("type") != "oauth"
        or auth.get("baseScopes") != ["workspace:use"]
        or auth.get("client")
        != {
            "mode": "provided",
            "clientId": "galadril-mcp-chatgpt",
            "tokenEndpointAuthMethod": "none",
        }
    ):
        raise ValueError("Unexpected Galadril OAuth resource or initial grant")


def package_plugin(
    output: Path, *, chatgpt_app_id: str | None = DEFAULT_CHATGPT_APP_ID
) -> None:
    """Write a reproducible archive after preparing its plugin metadata.

    Metadata errors are raised before opening the destination file.

    Args:
        output: Destination ZIP file.
        chatgpt_app_id: Registered hosted app ID, or None for a portable archive.

    Raises:
        ValueError: The app ID or a required manifest object is invalid.
        KeyError: A required hosted manifest field is absent.
    """
    app_id = chatgpt_app_id.removeprefix("plugin_") if chatgpt_app_id else None
    if chatgpt_app_id is not None and (
        app_id is None
        or not re.fullmatch(r"asdk_app_[A-Za-z0-9][A-Za-z0-9_-]*", app_id)
    ):
        raise ValueError("Expected a registered ChatGPT app ID (asdk_app_…).")

    manifest = _JSON_OBJECT.validate_json(
        (CLIENT_ROOT / "plugin.json").read_bytes(), strict=True
    )
    mcp = _JSON_OBJECT.validate_json(
        (CLIENT_ROOT / "mcp.json").read_bytes(), strict=True
    )
    hosted_files: dict[str, dict[str, JsonValue]] = {}
    if app_id is not None:
        extension = _object_field(
            _object_field(manifest, "extensions"), "com.openai"
        )
        interface = _object_field(extension, "interface")
        extension["apps"] = "./.app.json"
        hosted_files = {
            ".app.json": {
                "apps": {
                    f"dev-{app_id.removeprefix('asdk_app_')}": {"id": app_id}
                }
            },
            ".codex-plugin/plugin.json": {
                "name": manifest["name"],
                "version": manifest["version"],
                "description": manifest["description"],
                "author": manifest["author"],
                "interface": {
                    **interface,
                    "longDescription": manifest["description"],
                    "capabilities": [],
                },
                "skills": "./skills",
                "apps": "./.app.json",
                "mcpServers": "./.mcp.json",
            },
            ".mcp.json": {"mcpServers": _object_field(mcp, "mcpServers")},
        }

    _check_resource(mcp)
    payload = BytesIO()
    with ZipFile(payload, "w", compression=ZIP_DEFLATED) as archive:

        def write(name: str, data: bytes) -> None:
            archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)

        def write_json(name: str, data: dict[str, JsonValue]) -> None:
            write(name, (json.dumps(data, indent=2) + "\n").encode())

        for name, metadata in hosted_files.items():
            write_json(name, metadata)
        write_json("plugin.json", manifest)
        write_json("mcp.json", mcp)
        write(
            "assets/galadril.png",
            (CLIENT_ROOT / "assets/galadril.png").read_bytes(),
        )
        root = CLIENT_ROOT / "skills" / "galadril-workspace"
        discovery = SkillSource(root.name, tuple(skill_files(root)))
        for folder in (discovery, workspace_skill()):
            for relative, source in folder.resources:
                write(f"skills/{folder.name}/{relative}", source.read_bytes())
    output.write_bytes(payload.getvalue())


class _Arguments(argparse.Namespace):
    output: Path
    chatgpt_app_id: str
    portable: bool


def main() -> None:
    """Read packaging options and report invalid input as a CLI error."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--chatgpt-app-id",
        default=DEFAULT_CHATGPT_APP_ID,
        help="Registered ChatGPT app ID or its plugin_ form.",
    )
    mode.add_argument(
        "--portable", action="store_true", help="Omit the hosted app binding."
    )
    args = _Arguments()
    parser.parse_args(namespace=args)
    try:
        package_plugin(
            args.output,
            chatgpt_app_id=None if args.portable else args.chatgpt_app_id,
        )
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
