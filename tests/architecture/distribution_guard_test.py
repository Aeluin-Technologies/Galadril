"""Regression cases for production dependency and dispatch checks."""

import tempfile
import unittest
from pathlib import Path

from tests.architecture.distribution_guard import violations


class DistributionGuardTest(unittest.TestCase):
    def test_rejects_sources_routes_and_artifacts(self) -> None:
        bad = {
            "services/calculator/app.py": "from galadril_plugins.new_feature import run",
            "platform/sample/BUILD.bazel": 'deps = ["//plugins:sample"]',
            "front/app/view.vue": 'id === "utils.skill.email"',
            "infrastructure/docker/app.yaml": "GALADRIL_UTILS_TRACKER_IMAGE",
            "machine-learning/worker/BUILD.bazel": '"@application_sample//:distribution"',
            "services/worker/Cargo.toml": 'galadril-plugin-law = "*"',
            "services/worker/BUILD.bazel": 'deps = ["//tests/compatibility:applications"]',
            "services/research/app.py": '"contentieux_administratif.mcp.research"',
            "services/old/app.py": '"recours_contentieux_administratif.mcp.research"',
            "platform/worker/pyproject.toml": '"galadril-plugin-contentieux-administratif"',
            "platform/worker.py": "from galadril_plugins import sample",
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, value in bad.items():
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(value)
            self.assertEqual(
                violations(root, bad), [name + ":1" for name in bad]
            )
            self.assertEqual(
                violations(root, ["plugins/sample/app.py"]),
                ["plugins/sample/app.py"],
            )

    def test_permits_contracts_and_synthetic_fixtures(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "BUILD.bazel").write_text(
                'deps = ["//platform/plugin_sdk", "//platform/plugin_runtime"]'
            )
            self.assertEqual(
                violations(
                    root,
                    [
                        "BUILD.bazel",
                        "plugins/tests/fixtures/sample.py",
                        "tests/e2e/BUILD.bazel",
                    ],
                ),
                [],
            )


if __name__ == "__main__":
    unittest.main()
