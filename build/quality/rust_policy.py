"""Verify the Cargo policy and the expanded first-party Bazel target graph."""

import os
import re
import subprocess
import tomllib
from pathlib import Path
from typing import Literal
from xml.etree import ElementTree

from check import Finding
from pydantic import BaseModel

NEGATIVE_CONTROLS = {
    "//build/quality/fixtures:" + name
    for name in (
        "bad_docs",
        "format_violation",
        "lint_violation",
        "type_violation",
    )
}


def weakens_lints(value: str) -> bool:
    """Reject driver overrides, indirect flags and lint capping."""
    return bool(
        re.search(
            r"(?:^|[\s=,'\"\x1f])(?:-[AW]|--(?:allow|warn|force-warn|cap-lints)\b|@[^@/])",
            value,
        )
    )


def _lint_input(field: ElementTree.Element, item: ElementTree.Element) -> bool:
    """Distinguish a Bazel data path in rustc_env from a driver response file.

    A single location expression expands to a path. Its repository marker
    is part of the label. Mixed strings and all compiler options still use
    the raw driver checks.
    """
    value = item.get("value", "")
    if (
        field.get("name") == "rustc_env"
        and item in field.findall("pair/string[2]")
        and re.fullmatch(
            r"\$\(location @[a-zA-Z0-9_][a-zA-Z0-9_.-]*//:[a-zA-Z0-9_][a-zA-Z0-9_.-]*\)",
            value,
        )
    ):
        return False
    return weakens_lints(value)


def checked_targets(xml: str) -> list[str]:
    """Build the complete lint selection from Bazel's expanded rules."""
    labels: list[str] = []
    for rule in ElementTree.fromstring(xml).findall("rule"):
        label = rule.attrib["name"]
        if label in NEGATIVE_CONTROLS:
            continue
        for field in rule:
            name = field.get("name")
            for item in field.iter():
                value = item.get("value", "")
                if name == "lint_config" and value:
                    raise ValueError(f"{label}: custom lint configuration")
                if name == "tags" and re.sub("[-_]", "", value.lower()) in {
                    "noclippy",
                    "nolint",
                }:
                    raise ValueError(f"{label}: lint opt-out")
                if name in {
                    "rustc_flags",
                    "clippy_flags",
                    "rustc_env",
                } and _lint_input(field, item):
                    raise ValueError(f"{label}: lint override in {name}")
                if name == "target_compatible_with" and value.endswith(
                    "//:incompatible"
                ):
                    raise ValueError(f"{label}: excluded target")
        labels.append(label)
    if not labels:
        raise ValueError("No Rust targets selected")
    return sorted(labels)


class WorkspaceLints(BaseModel):
    """Only explicit denials and the lower-priority Clippy group are valid."""

    rust: dict[str, Literal["deny"] | dict[str, object]]
    clippy: dict[str, Literal["deny"] | dict[str, object]]

    def flags(self) -> list[str]:
        """Render the ordered Clippy driver flags for rules_rust."""
        if self.clippy.get("all") != {"level": "deny", "priority": -1}:
            raise ValueError("Expected clippy::all at priority -1")
        flags = ["warnings"]
        for name, level in self.rust.items():
            if name == "unexpected_cfgs" and level == {
                "level": "warn",
                "check-cfg": ["cfg(verus_keep_ghost)"],
            }:
                continue
            if level != "deny":
                raise ValueError(name)
            flags.append(name)
        flags.append("clippy::all")
        for name, level in self.clippy.items():
            if name != "all":
                if level != "deny":
                    raise ValueError(name)
                flags.append(f"clippy::{name}")
        return [
            f"build --@rules_rust//rust/settings:clippy_flag=-D{name}"
            for name in flags
        ]


def rust_flags(root: Path) -> list[str]:
    """Generate the checked-in Bazel flags from Cargo's workspace policy."""
    cargo = tomllib.loads((root / "Cargo.toml").read_text(encoding="utf-8"))
    return WorkspaceLints.model_validate(cargo["workspace"]["lints"]).flags()


def rust_policy(root: Path) -> list[Finding]:
    """Fail closed on stale driver flags or missing Cargo inheritance."""
    lines = (root / ".bazelrc").read_text(encoding="utf-8").splitlines()
    findings: list[Finding] = []
    actual = [line for line in lines if "rust/settings:clippy_flag" in line]
    for index, line in enumerate(lines, start=1):
        if line.startswith("#"):
            continue
        if (
            "rust/settings:" in line
            or "RUSTFLAGS" in line
            or "CLIPPY_ARGS" in line
        ) and (
            weakens_lints(line.partition("=")[2]) or "clippy_output" in line
        ):
            findings.append(
                Finding(".bazelrc", index, "rust-policy", "compiler override")
            )
    if actual != rust_flags(root):
        findings.append(
            Finding(".bazelrc", 1, "rust-policy", "stale Clippy flags")
        )
    files = subprocess.check_output(
        [
            "git",
            "-c",
            "core.fsmonitor=false",
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
            "*/Cargo.toml",
            ".cargo/config*",
            "*/.cargo/config*",
        ],
        cwd=root,
    )
    for name in os.fsdecode(files).split("\0"):
        if not name:
            continue
        manifest = tomllib.loads((root / name).read_text(encoding="utf-8"))
        if Path(name).name != "Cargo.toml":
            if weakens_lints((root / name).read_text(encoding="utf-8")):
                findings.append(
                    Finding(name, 1, "rust-policy", "Cargo override")
                )
            continue
        if manifest.get("lints") != {"workspace": True}:
            findings.append(
                Finding(name, 1, "rust-policy", "inherit workspace.lints")
            )
    return findings
