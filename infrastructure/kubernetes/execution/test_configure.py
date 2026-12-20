"""Validate the public role split for each supported deployment architecture."""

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

    def test_regeneration_cannot_overwrite_revocations(self) -> None:
        with tempfile.TemporaryDirectory() as parent:
            for arch in ("amd64", "arm64"):
                root = Path(parent) / arch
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
