"""Prove the quality gate rejects violations and accepts valid controls."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from check import Finding, architecture_violations
from main import basedpyright_command, check_python_ci, main, print_findings
from metrics import crap_violations
from rust_policy import checked_targets, rust_policy, weakens_lints
from tools import tool_command


class EngineeringGateTest(unittest.TestCase):
    """Use actual parsers and LCOV records to exercise rejection paths."""

    def test_global_rust_exemptions(self) -> None:
        """Reject inner exemptions even if conditional or justified."""
        for source in (
            '#![allow(dead_code, reason = "temporary")]',
            '#![r#allow(clippy::unwrap_used, reason = "legacy")]',
            "mod vault { #![cfg_attr(test, expect(unused))] }",
        ):
            with self.subTest(source=source):
                findings = architecture_violations("src/lib.rs", source)
                self.assertEqual(
                    [item.rule for item in findings], ["global-lint"]
                )

        for source in (
            "// #![allow(unused)]",
            '#[expect(dead_code, reason = "test harness")] fn helper() {}',
            "#![forbid(unsafe_code)]",
        ):
            self.assertFalse(architecture_violations("src/lib.rs", source))

    def test_rust_policy_cannot_be_weakened(self) -> None:
        """Reject group, conditional, module and self-suppressing exemptions."""
        for source in (
            "#[cfg_attr(test, allow(clippy::unwrap_used))] fn run() {}",
            "#[cfg_attr(unix, cfg_attr(test, expect(dead_code)))] fn run() {}",
            '#[expect(clippy::pedantic, reason = "broad")] fn run() {}',
            '#[expect(warnings, reason = "broad")] fn run() {}',
            '#[expect(unfulfilled_lint_expectations, reason = "stale")] fn run() {}',
            "#[expect(dead_code)] fn run() {}",
            '#[expect(dead_code, reason = "generated")] mod business {}',
            '#[allow(unsafe_code)] extern "C" fn ffi() {}',
            "#[warn(clippy::unwrap_used)] fn run() {}",
        ):
            with self.subTest(source=source):
                self.assertTrue(architecture_violations("src/lib.rs", source))
        self.assertTrue(
            architecture_violations(
                "platform/registry/src/lib.rs",
                '#[expect(missing_docs, reason = "generated")] pub mod proto { fn save() {} }',
            )
        )

    def test_cargo_and_bazel_cannot_diverge(self) -> None:
        """Check both inheritance and the exact driver command line."""
        with (
            tempfile.TemporaryDirectory() as directory,
            patch(
                "rust_policy.subprocess.check_output",
                return_value=b"vault/Cargo.toml\0",
            ),
        ):
            root = Path(directory)
            (root / "vault").mkdir()
            (root / "Cargo.toml").write_text(
                '[workspace.lints.rust]\nunsafe_code = "deny"\n'
                '[workspace.lints.clippy]\nall = { level = "deny", priority = -1 }\n'
                'unwrap_used = "deny"\n'
            )
            member = root / "vault/Cargo.toml"
            member.write_text("[package]\n")
            rc = root / ".bazelrc"
            rc.write_text("")
            self.assertEqual(len(rust_policy(root)), 2)
            member.write_text("[lints]\nworkspace = true\n")
            prefix = "build --@rules_rust//rust/settings:clippy_flag=-D"
            flags = "".join(
                prefix + name + "\n"
                for name in (
                    "warnings",
                    "unsafe_code",
                    "clippy::all",
                    "clippy::unwrap_used",
                )
            )
            rc.write_text(flags)
            self.assertFalse(rust_policy(root))
            rc.write_text(
                flags
                + "build --@rules_rust//rust/settings:extra_rustc_flags=-Aunsafe_code\n"
            )
            self.assertTrue(rust_policy(root))

    def test_rust_targets_reject_bypasses(self) -> None:
        """A manual target is checked, and a lint opt-out fails the gate."""
        rule = '<rule class="rust_test" name="//vault:test">{}</rule>'
        for field, value in (
            ("lint_config", "//custom:lints"),
            ("tags", "No-Clippy"),
            ("tags", "no_lint"),
            ("rustc_flags", "--cap-lints=warn"),
            ("rustc_flags", "-Aclippy::all"),
            ("rustc_flags", "--allow"),
            ("rustc_flags", "-Wclippy::unwrap_used"),
            ("rustc_flags", "--force-warn=clippy::all"),
            ("rustc_flags", "@flags"),
            ("target_compatible_with", "@platforms//:incompatible"),
        ):
            with self.subTest(field=field, value=value):
                attr = f'<list name="{field}"><string value="{value}"/></list>'
                with self.assertRaises(ValueError):
                    checked_targets(f"<query>{rule.format(attr)}</query>")
        manual = '<list name="tags"><string value="manual"/></list>'
        self.assertEqual(
            checked_targets(f"<query>{rule.format(manual)}</query>"),
            ["//vault:test"],
        )
        self.assertTrue(weakens_lints("--rustc_flags=-A warnings"))
        self.assertFalse(weakens_lints("-Ctarget-feature=+crt-static"))

    def test_rust_data_location_is_not_a_response_file(self) -> None:
        """Accept a complete external data location only in the environment."""
        location = "$(location @extension_contracts//:example_mail.gol)"

        def targets(field: str, value: str) -> list[str]:
            return checked_targets(
                '<query><rule class="rust_test" name="//gateway:contract">'
                f'<dict name="{field}"><pair><string value="CONTRACT"/>'
                f'<string value="{value}"/></pair></dict></rule></query>'
            )

        self.assertEqual(targets("rustc_env", location), ["//gateway:contract"])
        for value in (
            "@flags",
            "@$(location @repo//:args)",
            "$" + location,
            location + " -A warnings",
            location + " @flags",
            "$(location @repo//:args --cap-lints=allow)",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                targets("rustc_env", value)
        for field in ("rustc_flags", "clippy_flags"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                targets(field, location)

        key = (
            '<query><rule class="rust_test" name="//gateway:contract">'
            f'<dict name="rustc_env"><pair><string value="{location}"/>'
            '<string value="input"/></pair></dict></rule></query>'
        )
        with self.assertRaises(ValueError):
            checked_targets(key)

    def test_quality_cli_rejects_retired_advisory_commands(self) -> None:
        """A CI invocation cannot select a mode that accepts blocking findings."""

        def unexpected_source_discovery(_root: Path) -> list[str]:
            self.fail("An unsupported mode reached source discovery")

        for command in ("crap-ci",):
            with (
                self.subTest(command=command),
                patch.object(sys, "argv", ["check", command]),
                patch.dict(os.environ, {"BUILD_WORKSPACE_DIRECTORY": "."}),
                patch("main.source_paths", new=unexpected_source_discovery),
                self.assertRaises(SystemExit) as failure,
            ):
                main()
            self.assertEqual(failure.exception.code, 2)

    def test_ci_python_reports_diagnostics_without_accepting_tool_failures(
        self,
    ) -> None:
        report = json.dumps(
            {
                "summary": {
                    "filesAnalyzed": 1,
                    "errorCount": 1,
                    "warningCount": 0,
                    "informationCount": 0,
                },
                "generalDiagnostics": [
                    {
                        "severity": "error",
                        "message": "Type mismatch",
                        "file": "a.py",
                    }
                ],
            }
        ).encode()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "report.json"
            cases = (
                (1, report, b"", False, False),
                (1, report, b"", True, True),
                (2, report, b"", False, True),
                (1, report, b"Invalid configuration", False, True),
                (1, b"", b"", False, True),
                (
                    1,
                    report.replace(
                        b'"filesAnalyzed": 1', b'"filesAnalyzed": 0'
                    ),
                    b"",
                    False,
                    True,
                ),
                (0, report, b"", False, True),
            )
            for status, data, stderr, ruff_failed, blocked in cases:
                with (
                    self.subTest(
                        status=status,
                        data=data,
                        stderr=stderr,
                        ruff_failed=ruff_failed,
                    ),
                    patch("main._check_ruff", return_value=ruff_failed),
                    patch(
                        "main.subprocess.run",
                        return_value=subprocess.CompletedProcess(
                            ["basedpyright"], status, data, stderr
                        ),
                    ),
                ):
                    self.assertEqual(
                        check_python_ci(root, ["a.py"], output), blocked
                    )
                    self.assertEqual(output.read_bytes(), data)

    def test_basedpyright_passes_option_like_names_as_source_paths(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            name = "--project=unexpected.py"
            (root / name).touch()
            self.assertEqual(
                basedpyright_command(root, [name])[-1], str(root / name)
            )

    def test_basedpyright_uses_safe_module_search_path(self) -> None:
        """Launching the pinned analyzer cannot prepend the checkout."""
        self.assertEqual(
            tool_command("basedpyright"),
            [sys.executable, "-B", "-P", "-m", "basedpyright"],
        )

    def test_high_scores_and_missing_coverage_each_block_the_gate(self) -> None:
        high_score = Finding("rule.py", 1, "crap-block", "CRAP=31")
        missing = Finding("rule.py", 9, "coverage-missing", "unmeasured")
        intermediate = Finding("rule.py", 10, "crap-target", "CRAP=15")
        self.assertTrue(print_findings([high_score]))
        self.assertTrue(print_findings([missing]))
        self.assertFalse(print_findings([intermediate]))

    def test_ci_warns_on_high_crap_but_blocks_missing_evidence(self) -> None:
        high_score = Finding("rule.py", 1, "crap-block", "CRAP=31")
        missing = Finding("rule.py", 9, "coverage-missing", "unmeasured")

        with (
            patch.dict(os.environ, {"GITHUB_ACTIONS": "false"}),
            patch("builtins.print") as output,
        ):
            self.assertFalse(print_findings([high_score], warn_high_crap=True))
            output.assert_called_once_with(
                "warning: rule.py:1: crap-high: CRAP=31"
            )
        self.assertTrue(
            print_findings([high_score, missing], warn_high_crap=True)
        )

    def test_python_analyzers_reject_explicit_and_inferred_any(self) -> None:
        runfiles = Path(os.environ.get("TEST_SRCDIR", "."))
        root = runfiles / os.environ.get("TEST_WORKSPACE", "")
        config = root / "pyproject.toml"
        source = root / "build/quality/typing_violation.py.txt"
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory) / "violation.py"
            fixture.write_bytes(source.read_bytes())
            for module, args, expected in (
                (
                    "ruff",
                    ["format", "--check", "--config", str(config)],
                    ("File would be reformatted",),
                ),
                (
                    "ruff",
                    ["check", "--no-cache", "--config", str(config)],
                    ("I001",),
                ),
                (
                    "basedpyright",
                    ["--project", str(config)],
                    (
                        "reportExplicitAny",
                        "reportAny",
                        "reportUnknownParameterType",
                    ),
                ),
            ):
                with self.subTest(module=module, args=args):
                    result = subprocess.run(
                        [*tool_command(module), *args, str(fixture)],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    output = result.stdout + result.stderr
                    self.assertEqual(result.returncode, 1, output)
                    for diagnostic in expected:
                        self.assertIn(diagnostic, output)

    def test_rust_grouped_import_cannot_hide_adapter(self) -> None:
        self.assertTrue(
            architecture_violations(
                "services/example/src/domain/entity.rs",
                "use crate::{domain::Id, adapters::sql};",
            )
        )

    def test_ui_dynamic_import_cannot_reach_dashboard(self) -> None:
        self.assertTrue(
            architecture_violations(
                "front/ui/src/catalog.ts",
                "export const load = () => import('../../dashboard/app/catalog');",
            )
        )

    def test_host_must_not_import_an_installed_distribution(self) -> None:
        """A new specialization is protected without editing an allowlist."""
        for path in (
            "machine-learning/scribe/python/galadril_scribe/workflow.py",
            "services/example/src/catalog.py",
        ):
            with self.subTest(path=path):
                self.assertEqual(
                    [
                        issue.rule
                        for issue in architecture_violations(
                            path, "from galadril_plugins.example import tool"
                        )
                    ],
                    ["dependency-direction"],
                )
                self.assertFalse(
                    architecture_violations(
                        path, "from galadril_plugin_sdk import PluginManifest"
                    )
                )

    def test_domain_importing_adapter_is_rejected(self) -> None:
        path = "platform/example/src/example/domain/entity.py"
        self.assertEqual(
            len(architecture_violations(path, "from ..adapters import sql\n")),
            1,
        )
        self.assertEqual(
            architecture_violations(path, "from ..ports import Clock\n"), []
        )

    def test_type_suppression_is_rejected(self) -> None:
        self.assertEqual(
            len(
                architecture_violations(
                    "platform/example/src/example.py",
                    "from api import load  # pyright: ignore[reportAny]\n",
                )
            ),
            1,
        )

    def test_vue_template_suppression_is_rejected(self) -> None:
        self.assertEqual(
            len(
                architecture_violations(
                    "front/dashboard/app/Panel.vue",
                    "<template><!-- @vue-expect-error --><Panel /></template>",
                )
            ),
            1,
        )

    def test_comment_like_string_is_allowed(self) -> None:
        self.assertEqual(
            architecture_violations(
                "platform/example/src/example.py",
                'VALUE = "# pyright: ignore[reportAny]"\n',
            ),
            [],
        )

    def test_crap_uses_real_coverage_and_detects_missing_records(self) -> None:
        path = "rule.py"
        cases = "\n".join(f"    if value == {n}: return {n}" for n in range(7))
        source = f"def classify(value: int) -> int:\n{cases}\n    return -1\n"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / path).write_text(source, encoding="utf-8")
            self.assertEqual(
                [finding.rule for finding in crap_violations(root, [path], "")],
                ["coverage-missing"],
            )
            for hits, expected in [(0, ["crap-block"]), (1, [])]:
                with self.subTest(hits=hits):
                    records = "".join(
                        f"DA:{line},{hits}\n" for line in range(2, 10)
                    )
                    lcov = f"SF:{path}\n{records}end_of_record\n"
                    self.assertEqual(
                        [
                            finding.rule
                            for finding in crap_violations(root, [path], lcov)
                        ],
                        expected,
                    )

    def test_score_thirty_requires_review(self) -> None:
        path = "rule.py"
        cases = "\n".join(f"    if value == {n}: return {n}" for n in range(4))
        source = f"def classify(value: int) -> int:\n{cases}\n    return -1\n"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / path).write_text(source, encoding="utf-8")
            findings = crap_violations(
                root, [path], f"SF:{path}\nDA:2,0\nend_of_record\n"
            )
            self.assertEqual(
                [finding.rule for finding in findings], ["crap-target"]
            )
            self.assertTrue(
                any("CRAP=30.0000" in finding.detail for finding in findings)
            )

    def test_coverage_from_a_different_path_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "src").mkdir()
            (root / "src/rule.py").write_text(
                "def one() -> int:\n    return 1\n", encoding="utf-8"
            )
            findings = crap_violations(
                root,
                ["src/rule.py"],
                "SF:other/src/rule.py\nDA:2,1\nend_of_record\n",
            )
            self.assertEqual(
                [finding.rule for finding in findings], ["coverage-missing"]
            )


if __name__ == "__main__":
    unittest.main()
