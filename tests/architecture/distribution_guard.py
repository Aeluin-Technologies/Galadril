"""Check tracked platform inputs before dependency resolution or toolchain download."""

import re
import subprocess
from collections.abc import Iterable
from pathlib import Path

_ROOTS = {"platform", "services", "front", "machine-learning", "infrastructure"}
_DISTRIBUTION = r"(?:law|utils|(?:recours[._-])?contentieux[._-]administratif|contentieux[._-]judiciaire)"
_PACKAGE = re.compile(
    r"galadril[._-]plugin[._-]" + _DISTRIBUTION + r"\b"
    r"|galadril_plugins[./][a-zA-Z0-9_]|(?:from|import)\s+galadril_plugins\b"
    r"|//plugins(?::|/(?!tests:))"
    r"|(?:^|[\"'/ ])plugins/" + _DISTRIBUTION + r"\b"
    r"|@application_[a-z_]+//"
)
_DISPATCH = re.compile(
    r"\b"
    + _DISTRIBUTION
    + r"\.(?:algorithm|input|output|mcp|model|skill|service)\."
    r"|\bGALADRIL_UTILS_|\butils-email\b|/internal/utils/|\bx-utils-"
)
_BUILD_INPUTS = {
    "BUILD.bazel",
    "MODULE.bazel",
    "pyproject.toml",
    "Cargo.toml",
    "Cargo.lock",
    "uv.lock",
    "build/uv-project.toml",
    ".bazelrc",
}


def violations(root: Path, inputs: Iterable[str]) -> list[str]:
    """Protect host sources and dependency roots while keeping test fixtures separate."""
    failures: list[str] = []
    for name in inputs:
        path = Path(name)
        if name.startswith("plugins/") and not (
            name.startswith("plugins/tests/")
            or name in {"plugins/BUILD.bazel", "plugins/README.md"}
        ):
            failures.append(name)
            continue
        if (
            not path.parts
            or "tests" in path.parts
            or name.startswith("front/dashboard/demo/")
        ):
            continue
        if name == "build/modules/compatibility.MODULE.bazel":
            continue
        build_input = (
            name in _BUILD_INPUTS
            or path.suffix in {".bazel", ".bzl"}
            or path.name in {"Cargo.toml", "pyproject.toml"}
        )
        source = path.parts[0] in _ROOTS and (
            path.suffix
            in {
                ".py",
                ".kt",
                ".rs",
                ".ts",
                ".vue",
                ".json",
                ".yaml",
                ".yml",
                ".config",
            }
            or path.name == ".env.example"
        )
        if (
            not (build_input or source)
            or path.name.startswith("test_")
            or path.name.endswith(
                ("_test.rs", "_tests.rs", ".test.ts", ".spec.ts")
            )
        ):
            continue
        for line, text in enumerate((root / path).read_text().splitlines(), 1):
            if (
                _PACKAGE.search(text)
                or _DISPATCH.search(text)
                or (
                    path.parts[0] in _ROOTS
                    and re.search(r"//tests/compatibility:(?!__pkg__)", text)
                )
            ):
                failures.append(f"{name}:{line}")
    return failures


def main() -> None:
    """Fail closed on unavailable tracked files and report only locations."""
    tracked = (
        subprocess.check_output(["git", "ls-files", "-z"]).decode().split("\0")
    )
    failures = violations(Path.cwd(), tracked)
    if failures:
        raise SystemExit(
            "Distribution dependency in host inputs\n" + "\n".join(failures)
        )


if __name__ == "__main__":
    main()
