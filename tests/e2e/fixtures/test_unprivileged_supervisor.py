"""Verify the Bazel coverage output boundary without changing ownership."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from unprivileged_supervisor import open_bazel_test_coverage_directory

_TEST_TARGET = "//platform/vision/plugin_launcher:launcher_test"
_TEST_PATH = Path("platform/vision/plugin_launcher")


class SupervisorCoverageDirectoryTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        output = self.root / "bazel-out/k8-fastbuild"
        self.runfiles = (
            output / "bin" / _TEST_PATH / "launcher_test.runfiles/_main"
        )
        self.runfiles.mkdir(parents=True)
        self.coverage_root = output / "testlogs/_coverage"
        self.test_output = _TEST_PATH / "launcher_test/test"

    def test_opens_only_the_derived_test_output(self) -> None:
        output = self.coverage_root / self.test_output
        output.mkdir(parents=True)

        with open_bazel_test_coverage_directory(
            str(output), self.runfiles, _TEST_TARGET
        ) as directory:
            self.assertTrue(
                os.path.samestat(os.fstat(directory), output.stat())
            )

    def test_opens_only_the_derived_remote_coverage_output(self) -> None:
        output = (
            self.coverage_root.parent / _TEST_PATH / "launcher_test/_coverage"
        )
        output.mkdir(parents=True)
        with open_bazel_test_coverage_directory(
            str(output), self.runfiles, _TEST_TARGET
        ) as directory:
            self.assertTrue(
                os.path.samestat(os.fstat(directory), output.stat())
            )

        for wrong in (
            output.parent,
            output.parent.parent / "other_test/_coverage",
            output / "../_coverage",
        ):
            with self.assertRaisesRegex(ValueError, "test output"):
                with open_bazel_test_coverage_directory(
                    str(wrong), self.runfiles, _TEST_TARGET
                ):
                    self.fail("Opened an unbound remote output")

    def test_rejects_a_symbolic_remote_output(self) -> None:
        output = (
            self.coverage_root.parent / _TEST_PATH / "launcher_test/_coverage"
        )
        output.parent.mkdir(parents=True)
        output.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(OSError):
            with open_bazel_test_coverage_directory(
                str(output), self.runfiles, _TEST_TARGET
            ):
                self.fail("Followed a symbolic remote output")

    def test_rejects_an_existing_directory_outside_this_test(self) -> None:
        wrong = self.coverage_root / _TEST_PATH / "other_test/test"
        wrong.mkdir(parents=True)

        with self.assertRaisesRegex(ValueError, "test output"):
            with open_bazel_test_coverage_directory(
                str(wrong), self.runfiles, _TEST_TARGET
            ):
                self.fail("Opened another test's output")

    def test_rejects_a_symbolic_ancestor(self) -> None:
        other = self.root / "other"
        (other / self.test_output).mkdir(parents=True)
        self.coverage_root.parent.mkdir(parents=True)
        self.coverage_root.symlink_to(other, target_is_directory=True)

        with self.assertRaises(OSError):
            with open_bazel_test_coverage_directory(
                str(self.coverage_root / self.test_output),
                self.runfiles,
                _TEST_TARGET,
            ):
                self.fail("Followed a symbolic directory")


if __name__ == "__main__":
    unittest.main()
