"""Identifiers shared by the independent Signalprobe test services."""

from hashlib import sha256
from typing import Final

from pydantic import JsonValue

CAPABILITY_ID: Final = "signalprobe.mcp.find"
CAPABILITY_VERSION: Final = "7.2.1"
SKILL_ID: Final = "signalprobe.skill.count"
TOOL: Final = "count_signals"
SCOPE: Final = "signals:read"
PATH: Final = "/signalprobe/mcp"
WORKLOAD: Final = "signalprobe-mcp"
AUDIENCE: Final = f"https://{WORKLOAD}:8443{PATH}"
MODEL_TOOL: Final = (
    f"mcp_{TOOL}_{sha256(f'{CAPABILITY_ID}:{TOOL}'.encode()).hexdigest()[:16]}"
)
CALL_ID: Final = "signalprobe-count"


def operator_routes(artifact_sha256: str) -> dict[str, JsonValue]:
    """Use exactly the same identity and digest for operator routing and Registry."""
    return {
        WORKLOAD: {
            "artifact_sha256": artifact_sha256,
            "audience": AUDIENCE,
            "endpoint": AUDIENCE,
        }
    }
