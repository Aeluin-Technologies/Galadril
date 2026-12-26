"""Run launcher fixtures under an unprivileged Linux supervisor."""

from __future__ import annotations

import os
import re
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

_TEST_UID = 65534
_TEST_GID = 65534


_LABEL_COMPONENT = r"[A-Za-z0-9_][A-Za-z0-9_.-]*"
_TEST_LABEL = re.compile(
    rf"//({_LABEL_COMPONENT}(?:/{_LABEL_COMPONENT})*):({_LABEL_COMPONENT})"
)
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


@contextmanager
def open_bazel_test_coverage_directory(
    requested: str, runfiles_workspace: Path, label: str
) -> Generator[int]:
    """Open this test's exact Bazel output without traversing symbolic links.

    The test bootstrap supplies the actual runfiles working directory. Bazel
    writes the unsharded test's coverage next to the corresponding runfiles
    configuration. The requested environment path is only a consistency check.
    """
    parsed = _TEST_LABEL.fullmatch(label)
    if (
        parsed is None
        or not runfiles_workspace.is_absolute()
        or runfiles_workspace.name != "_main"
    ):
        raise ValueError("Expected Bazel main-workspace test runfiles")

    package, target = parsed.group(1, 2)
    package_parts = package.split("/")
    configuration = runfiles_workspace.parent
    for component in reversed(("bin", *package_parts, f"{target}.runfiles")):
        if configuration.name != component:
            raise ValueError("Bazel runfiles do not match the test label")
        configuration = configuration.parent
    if configuration.parent.name != "bazel-out":
        raise ValueError("Expected a Bazel output configuration directory")

    # Bazel may expose coverage as a declared output of the remote test.
    # Derive both exact layouts from the trusted runfiles and target. Never
    # resolve or normalize the caller's path before the equality check.
    logs = configuration / "testlogs"
    output = logs / package / target / "_coverage"
    if requested != str(output):
        output = logs / "_coverage" / package / target / "test"
    if requested != str(output):
        raise ValueError(
            "Coverage directory does not match the Bazel test output"
        )

    # rules_python replaces its report while resolving runfile source paths.
    # Hold the exact directory FD so that the caller can transfer only its owner.
    descriptor = os.open(output.anchor, _DIRECTORY_FLAGS)
    try:
        for component in output.parts[1:]:
            child = os.open(component, _DIRECTORY_FLAGS, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        yield descriptor
    finally:
        os.close(descriptor)


def drop_supervisor_privileges() -> None:
    """Drop the Firecracker runner's root identity before starting the launcher."""
    supervisor_uid = os.getuid()
    if supervisor_uid != 0:
        return

    if coverage_dir := os.environ.get("COVERAGE_DIR"):
        with open_bazel_test_coverage_directory(
            coverage_dir, Path.cwd(), os.environ.get("TEST_TARGET", "")
        ) as directory:
            if os.fstat(directory).st_uid != supervisor_uid:
                raise PermissionError(
                    "Unexpected Bazel coverage directory owner"
                )
            os.fchown(directory, _TEST_UID, _TEST_GID)

    os.setgroups([])
    os.setgid(_TEST_GID)
    os.setuid(_TEST_UID)
