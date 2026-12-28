"""Private, single-assignment artifacts for unsharded Bazel benchmark tests."""

import os
from collections.abc import Generator
from contextlib import contextmanager
from io import BufferedWriter
from pathlib import Path

from science.files import exclusive_writer


def output_directory() -> Path:
    """Derive the test's own output tree from the BuildBuddy runfiles layout.

    The launcher owns the working directory. Its output variable must agree
    with the target and configuration, and cannot choose a different root.
    A new execution layout requires a separate qualification.
    """
    runfiles = Path.cwd().parent
    if runfiles.suffix != ".runfiles":
        raise ValueError("Expected Bazel runfiles")
    for ancestor in runfiles.parents:
        if (
            ancestor.name == "bin"
            and ancestor.parent.parent.name == "bazel-out"
        ):
            label = runfiles.relative_to(ancestor).with_suffix("")
            expected = ancestor.parent / "testlogs" / label / "test.outputs"
            if os.environ.get("TEST_UNDECLARED_OUTPUTS_DIR") == str(expected):
                return expected
            break
    raise ValueError("Evidence directory does not belong to this test")


@contextmanager
def create(name: str) -> Generator[BufferedWriter]:
    """Create one file exclusively in the test's output directory."""
    if Path(name).name != name or name in {"", ".", ".."}:
        raise ValueError("Expected a single evidence file name")
    with exclusive_writer(output_directory() / name) as stream:
        yield stream


def publish(name: str, data: bytes) -> None:
    """Write one complete buffered value, preserving earlier evidence."""
    with create(name) as stream:
        stream.write(data)
