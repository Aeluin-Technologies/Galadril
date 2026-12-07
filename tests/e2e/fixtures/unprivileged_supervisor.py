"""Run launcher fixtures under an unprivileged Linux supervisor."""

from __future__ import annotations

import os

_TEST_UID = 65534
_TEST_GID = 65534


def drop_supervisor_privileges() -> None:
    """Drop the Firecracker runner's root identity before starting the launcher."""
    supervisor_uid = os.getuid()
    if supervisor_uid != 0:
        return

    if coverage_dir := os.environ.get("COVERAGE_DIR"):
        # Bazel created this per-test output directory. The rules_python LCOV
        # writer replaces its report while resolving runfile source paths.
        if not os.path.isabs(coverage_dir):
            raise ValueError("Expected an absolute Bazel coverage directory")
        directory = os.open(
            coverage_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        )
        try:
            if os.fstat(directory).st_uid != supervisor_uid:
                raise PermissionError(
                    "Unexpected Bazel coverage directory owner"
                )
            os.fchown(directory, _TEST_UID, _TEST_GID)
        finally:
            os.close(directory)

    os.setgroups([])
    os.setgid(_TEST_GID)
    os.setuid(_TEST_UID)
