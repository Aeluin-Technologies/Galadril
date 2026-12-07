"""Export an operator contract from the exact packaged provider tool schema."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from provider import register_tools
from pydantic import JsonValue, TypeAdapter
from signalprobe_contract import (
    AUDIENCE,
    CAPABILITY_ID,
    CAPABILITY_VERSION,
    SCOPE,
    TOOL,
    WORKLOAD,
    operator_routes,
)

_OBJECT = TypeAdapter(dict[str, JsonValue])


async def build_catalog(artifact_sha256: str) -> dict[str, JsonValue]:
    """Pin the deployment's artefact and independently derive its approved schema."""
    if re.fullmatch(r"[a-f0-9]{64}", artifact_sha256) is None:
        raise ValueError(
            "An exact Signalprobe provider OCI manifest digest is required"
        )
    server = MCPServer[None]("Signalprobe release metadata")
    register_tools(server)
    (tool,) = await server.list_tools()
    if tool.name != TOOL or not tool.description:
        raise ValueError("Unexpected Signalprobe release tool")
    return {
        "capabilities": [
            {
                "capability_id": CAPABILITY_ID,
                "capability_version": CAPABILITY_VERSION,
                "mcp_binding": {
                    "artifact_sha256": artifact_sha256,
                    "workload_alias": WORKLOAD,
                    "audience": AUDIENCE,
                    "scopes": [SCOPE],
                    "tools": [
                        {
                            "name": tool.name,
                            "description": tool.description,
                            "input_schema": _OBJECT.validate_python(
                                tool.input_schema
                            ),
                            "output_schema": _OBJECT.validate_python(
                                tool.output_schema
                            ),
                        }
                    ],
                },
            }
        ],
    }


class _Options(argparse.Namespace):
    provider_manifest_sha256: str
    registry_catalog: Path
    scribe_routes: Path


def main() -> None:
    """Write inputs for Registry and the host's Scribe route configuration."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider-manifest-sha256", required=True)
    parser.add_argument("--registry-catalog", type=Path, required=True)
    parser.add_argument("--scribe-routes", type=Path, required=True)
    args = _Options()
    parser.parse_args(namespace=args)
    digest = args.provider_manifest_sha256
    inventory = asyncio.run(build_catalog(digest))
    args.registry_catalog.write_text(
        json.dumps(inventory, sort_keys=True) + "\n", encoding="utf-8"
    )
    args.scribe_routes.write_text(
        json.dumps(operator_routes(digest), sort_keys=True) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
