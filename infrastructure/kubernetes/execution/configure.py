"""Generate secret-free operator bindings from reviewed Linux binary digests."""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Pin:
    """An approved executable digest, independent of its container image pin."""

    sha256: str

    def __post_init__(self) -> None:
        if (
            not re.fullmatch(r"[a-f0-9]{64}", self.sha256)
            or self.sha256 == "0" * 64
        ):
            raise ValueError("Expected a nonzero lowercase SHA-256 digest")

    def octets(self) -> list[int]:
        """Encode a pin in the controller's fixed-size byte representation."""
        return list(bytes.fromhex(self.sha256))


def compile_policy(
    verdict: Pin, workspace: Pin, arch: str
) -> dict[str, dict[str, str]]:
    """Construct exactly the two dedicated classes provisioned by the overlay."""
    if verdict == workspace or arch not in {"amd64", "arm64"}:
        raise ValueError("Invalid runtime identity")
    triple = "x86_64-linux-gnu" if arch == "amd64" else "aarch64-linux-gnu"
    slots: list[dict[str, object]] = []
    approvals: dict[str, str] = {}
    files: dict[str, dict[str, str]] = {"approvals": approvals}
    for name, service, pin, workspace_mode in (
        ("verdict", "gateway", verdict, False),
        ("workspace", "document-compiler", workspace, True),
    ):
        budget = {
            "cpu_millis": 500,
            "memory_bytes": (1024 if workspace_mode else 512) << 20,
            "scratch_bytes": (64 if workspace_mode else 0) << 20,
        }
        scope: dict[str, object] = {
            "service": service,
            "profile": name + ".v1",
            "artifact": pin.octets(),
        }
        slot: dict[str, object] = {"name": name, **scope, "budget": budget}
        slots.append(slot)
        approvals[name + ".json"] = json.dumps(
            {
                **scope,
                **budget,
                "lifetime_ms": 90000 if workspace_mode else 10000,
            }
        )
        environment: dict[str, str] = {}
        if workspace_mode:
            environment = {
                "PATH": "/",
                "LANG": "C.UTF-8",
                "TECTONIC_UNTRUSTED_MODE": "1",
                "SOURCE_DATE_EPOCH": "0",
                "DOCUMENT_COMPILER_WORKER_ROOTFS": "/worker-root",
                "DOCUMENT_COMPILER_WORKSPACE": "@WORK@",
                "DOCUMENT_COMPILER_PARENT_PID": "@PARENT@",
                "TMPDIR": "@WORK@",
                "HOME": "@WORK@",
                "LD_LIBRARY_PATH": f"/worker-root/usr/lib/{triple}:/worker-root/lib/{triple}",
            }
        runtime: dict[str, object] = {
            "slot": slot,
            "program": "/worker-root/compiler-worker"
            if workspace_mode
            else "/upload-inspector",
            "args": [] if workspace_mode else ["@PARENT@"],
            "wall_seconds": 60 if workspace_mode else 10,
            "output_limit": 16 << 20 if workspace_mode else 0,
            "environment": environment,
        }
        files[name] = {"runtime.json": json.dumps(runtime)}
    files["policy"] = {
        "policy.json": json.dumps(
            {
                "per_tenant": 1,
                "per_service": 1,
                "capacity": {
                    "cpu_millis": 1000,
                    "memory_bytes": 1536 << 20,
                    "scratch_bytes": 64 << 20,
                },
                "slots": slots,
            }
        ),
        "revoked.json": "[]",
    }
    return files


def generate(directory: Path, verdict: Pin, workspace: Pin, arch: str) -> None:
    """Write a fresh deployment only. Never replace a journal or denial list."""
    files = compile_policy(verdict, workspace, arch)
    directory.mkdir(mode=0o750, exist_ok=False)
    resources: list[dict[str, object]] = []
    for group, entries in files.items():
        target = directory / group
        target.mkdir()
        for filename, content in entries.items():
            (target / filename).write_text(content + "\n", encoding="utf-8")
        resources.append(
            {
                "apiVersion": "v1",
                "kind": "ConfigMap",
                "immutable": True,
                "metadata": {
                    "name": f"execution-{group}-v1",
                    "namespace": "galadril"
                    if group == "approvals"
                    else "document-compilation",
                },
                "data": {
                    key: value
                    for key, value in entries.items()
                    if key != "revoked.json"
                },
            }
        )
    # The mutable denial feed must be separately initialized or restored.
    (directory / "bindings.json").write_text(
        json.dumps(
            {"apiVersion": "v1", "kind": "List", "items": resources}, indent=2
        )
        + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    if len(sys.argv) != 5:
        raise SystemExit(
            "Expected OUTPUT_DIR INSPECTOR_SHA256 WORKER_SHA256 amd64|arm64"
        )
    generate(Path(sys.argv[1]), Pin(sys.argv[2]), Pin(sys.argv[3]), sys.argv[4])
