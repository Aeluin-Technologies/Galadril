"""Validate the public role split for each supported deployment architecture."""

import contextlib
import tempfile
import unittest
from pathlib import Path

from infrastructure.kubernetes.execution.configure import (
    Pin,
    compile_policy,
    generate,
)


class ConfigurationTest(unittest.TestCase):
    def test_pins_are_mandatory_and_distinct(self) -> None:
        for value in ("0" * 64, "a" * 63, "F" * 64, "g" * 64, "a" * 64 + "\n"):
            with self.assertRaises(ValueError):
                Pin(value)
        with self.assertRaises(ValueError):
            compile_policy(Pin("a" * 64), Pin("a" * 64), "amd64")
        with self.assertRaises(ValueError):
            compile_policy(Pin("a" * 64), Pin("b" * 64), "unknown")

    def test_output_must_remain_in_the_staging_directory(self) -> None:
        """Neither an absolute sibling nor a link may redirect provisioning."""
        with tempfile.TemporaryDirectory() as parent:
            base = Path(parent).resolve()
            work = base / "stage"
            work.mkdir()
            (work / "alias").symlink_to(base)
            with contextlib.chdir(work):
                for output in (
                    Path("../out"),
                    base / "outside",
                    Path("alias/new"),
                ):
                    with self.assertRaises(ValueError):
                        generate(output, Pin("a" * 64), Pin("b" * 64), "amd64")
                    self.assertFalse(output.exists())

    def test_nested_staging_preserves_existing_files(self) -> None:
        """Use an existing parent and never replace a linked destination."""
        with tempfile.TemporaryDirectory() as parent, contextlib.chdir(parent):
            staging = Path("nested")
            staging.mkdir()
            pins = (Pin("a" * 64), Pin("b" * 64))
            generate(staging / "valid", *pins, "amd64")
            self.assertTrue((staging / "valid/bindings.json").is_file())
            alias = staging / "alias"
            alias.symlink_to("missing")
            with self.assertRaises(FileExistsError):
                generate(alias, *pins, "amd64")
            self.assertFalse((staging / "missing").exists())

    def test_regeneration_cannot_overwrite_revocations(self) -> None:
        with tempfile.TemporaryDirectory() as parent, contextlib.chdir(parent):
            for arch in ("amd64", "arm64"):
                root = Path(parent).resolve() / arch
                generate(root, Pin("a" * 64), Pin("b" * 64), arch)
                denial = root / "policy" / "revoked.json"
                denial.write_text("retained")
                with self.assertRaises(FileExistsError):
                    generate(root, Pin("a" * 64), Pin("b" * 64), arch)
                self.assertEqual(denial.read_text(), "retained")
                self.assertNotIn(
                    "revoked.json", (root / "bindings.json").read_text()
                )
                self.assertNotIn(
                    "authority", (root / "workspace/runtime.json").read_text()
                )
                self.assertNotIn(
                    "compiler-worker",
                    (root / "verdict/runtime.json").read_text(),
                )


if __name__ == "__main__":
    unittest.main()
