"""Prove coverage identity, provenance and classification independently of CI."""

import json
import os
import sys
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from coverage_records import read_lcov
from evidence import capture, open_evidence, source_fingerprint
from main import main
from metrics import CoverageStatus, measure, summarize


class CoverageContractTest(unittest.TestCase):
    def test_quality_cli_checks_bazel_receipt_before_reporting(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "rule.py"
            source.write_text(
                "def run() -> bool:\n    return True\n", encoding="utf-8"
            )
            (root / "run.lcov").write_text(
                "SF:rule.py\nDA:2,1\nend_of_record\n", encoding="utf-8"
            )
            (root / "events.json").write_text(
                '{"started":{"uuid":"00000000-0000-4000-8000-000000000001",'
                '"command":"coverage","buildToolVersion":"9.3.0"}}\n'
                '{"finished":{"exitCode":{"code":0}},"lastMessage":true}\n',
                encoding="utf-8",
            )
            fingerprint = source_fingerprint(root, ["rule.py"])
            with (
                patch.dict(
                    os.environ, {"BUILD_WORKSPACE_DIRECTORY": directory}
                ),
                patch("main.source_paths", return_value=["rule.py"]),
            ):
                for args in (
                    ["crap"],
                    ["capture", "--artifact", "artifact"],
                    ["crap", "--artifact", "artifact", "--lcov", "run.lcov"],
                ):
                    with (
                        patch.object(sys, "argv", ["check", *args]),
                        self.assertRaises(SystemExit) as failure,
                    ):
                        main()
                    self.assertEqual(failure.exception.code, 2)

                for args in (
                    ["architecture"],
                    ["fingerprint"],
                    ["python-sources", "--output", "sources.txt"],
                    [
                        "capture",
                        "--artifact",
                        "artifact",
                        "--lcov",
                        "run.lcov",
                        "--events",
                        "events.json",
                        "--before",
                        fingerprint,
                    ],
                    [
                        "crap",
                        "--artifact",
                        "artifact",
                        "--output",
                        "result.json",
                    ],
                ):
                    with (
                        self.subTest(args=args),
                        patch.object(sys, "argv", ["check", *args]),
                    ):
                        self.assertEqual(main(), 0)
                self.assertEqual(
                    (root / "sources.txt").read_text(encoding="utf-8"),
                    "rule.py\n",
                )
                self.assertIn(
                    '"name": "run"',
                    (root / "result.json").read_text(encoding="utf-8"),
                )

                source.write_text(
                    "def run() -> bool:\n    return False\n", encoding="utf-8"
                )
                with (
                    patch.object(
                        sys,
                        "argv",
                        ["check", "crap", "--artifact", "artifact"],
                    ),
                    self.assertRaises(ValueError),
                ):
                    main()

    def test_ci_metric_warnings_preserve_coverage_collection_failures(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            paths = ["measured.py", "unmeasured.py"]
            cases = "\n".join(
                f"    if value == {n}: return {n}" for n in range(7)
            )
            (root / "measured.py").write_text(
                f"def classify(value: int) -> int:\n{cases}\n    return -1\n",
                encoding="utf-8",
            )
            (root / "unmeasured.py").write_text(
                "def run() -> bool:\n    return True\n", encoding="utf-8"
            )
            lcov = root / "run.lcov"
            records = "".join(f"DA:{line},0\n" for line in range(2, 10))
            lcov.write_text(
                f"SF:measured.py\n{records}end_of_record\n", encoding="utf-8"
            )
            artifact = root / "artifact"
            arguments = [
                "check",
                "crap",
                "--warn-high-crap",
                "--warn-missing-coverage",
                "--artifact",
                "artifact",
                "--output",
                "result.json",
            ]
            with (
                patch.dict(
                    os.environ,
                    {
                        "BUILD_WORKSPACE_DIRECTORY": directory,
                        "GITHUB_ACTIONS": "true",
                    },
                ),
                patch("main.source_paths", return_value=paths),
                patch.object(sys, "argv", arguments),
            ):
                for status in (0, 3):
                    events = (
                        '{"started":{"uuid":"00000000-0000-4000-8000-000000000001",'
                        '"command":"coverage","buildToolVersion":"9.3.0"}}\n'
                        f'{{"finished":{{"exitCode":{{"code":{status}}}}},'
                        '"lastMessage":true}\n'
                    )
                    capture(
                        root,
                        paths,
                        lcov,
                        events,
                        source_fingerprint(root, paths),
                        artifact,
                    )
                    with (
                        self.subTest(status=status),
                        patch("builtins.print") as output,
                    ):
                        self.assertEqual(main(), int(status != 0))
                        output.assert_any_call(
                            "::warning::measured.py:1: crap-high: classify CC=8 "
                            "coverage=0.00%25 CRAP=72.0000"
                        )
                        output.assert_any_call(
                            "::warning::unmeasured.py:1: coverage-missing: run CC=1"
                        )
                    report = (root / "result.json").read_text(encoding="utf-8")
                    self.assertIn('"name": "classify"', report)
                    self.assertIn('"name": "run"', report)

                (artifact / "coverage.lcov").write_text(
                    "corrupt", encoding="utf-8"
                )
                with self.assertRaisesRegex(
                    ValueError, "LCOV digest does not match"
                ):
                    main()

    def test_explicit_executor_root_does_not_match_another_checkout(
        self,
    ) -> None:
        text = (
            "SF:/buildbuddy-execroot/src/rule.py\nDA:2,1\nend_of_record\n"
            "SF:/unrelated/src/rule.py\nDA:2,0\nend_of_record\n"
        )
        sources = read_lcov(
            text, {"src/rule.py": 3}, (Path("/buildbuddy-execroot"),)
        )
        self.assertEqual(sources["src/rule.py"].lines, {2: True})

    def test_legacy_python_exit_arc_is_not_a_source_line(self) -> None:
        text = "SF:src/rule.py\nBRDA:0,1,1,1\nDA:2,0\nend_of_record\n"
        records = read_lcov(text, {"src/rule.py": 2}, ())
        self.assertEqual(records["src/rule.py"].percent(1, 2), 0.0)

    def test_merge_normalized_copies_by_branch_identity(self) -> None:
        text = (
            "SF:/buildbuddy-execroot/src/rule.rs\nDA:2,0\n"
            "BRDA:2,0,0,-\nBRDA:2,0,1,1\nend_of_record\n"
            "SF:src/rule.rs\nDA:2,1\n"
            "BRDA:2,0,0,1\nBRDA:2,0,1,0\nend_of_record\n"
        )
        records = read_lcov(
            text, {"src/rule.rs": 3}, (Path("/buildbuddy-execroot"),)
        )
        self.assertEqual(records["src/rule.rs"].percent(2, 2), 100.0)
        self.assertEqual(len(records["src/rule.rs"].branches), 2)

    def test_python_branch_identity_is_independent_of_hits(self) -> None:
        text = (
            "SF:/buildbuddy-execroot/src/rule.py\n"
            "BRDA:2,0,jump to line 4,1\n"
            "BRDA:2,0,jump to line 5,0\n"
            "BRDA:3,0,jump to line 4,0\nend_of_record\n"
            "SF:src/rule.py\n"
            "BRDA:2,0,jump to line 4,0\n"
            "BRDA:2,0,jump to line 5,1\n"
            "BRDA:3,0,jump to line 4,0\nend_of_record\n"
        )

        records = read_lcov(
            text, {"src/rule.py": 5}, (Path("/buildbuddy-execroot"),)
        )

        self.assertEqual(
            records["src/rule.py"].branches,
            {
                (2, "0", "jump to line 4"): True,
                (2, "0", "jump to line 5"): True,
                (3, "0", "jump to line 4"): False,
            },
        )

    def test_rejects_mixed_python_branch_identity_formats(self) -> None:
        for record_separator in ("", "end_of_record\nSF:src/rule.py\n"):
            text = (
                "SF:/buildbuddy-execroot/src/rule.py\n"
                "BRDA:4,1,0,1\nBRDA:5,1,1,-\n"
                f"{record_separator}BRDA:2,0,jump to line 4,0\n"
                "BRDA:2,0,jump to line 5,1\nend_of_record\n"
            )
            with (
                self.subTest(record_separator=record_separator),
                self.assertRaisesRegex(
                    ValueError, "Conflicting Python branch identity formats"
                ),
            ):
                read_lcov(
                    text, {"src/rule.py": 5}, (Path("/buildbuddy-execroot"),)
                )

    def test_reject_stale_line_numbers_and_incomplete_records(self) -> None:
        for record in (
            "SF:src/rule.py\nDA:9,1\nend_of_record\n",
            "SF:src/rule.py\nDA:2,1\n",
            "SF:src/rule.py\nBRDA:2,0,0,bad\nend_of_record\n",
        ):
            with self.subTest(record=record), self.assertRaises(ValueError):
                read_lcov(record, {"src/rule.py": 3}, ())

    def test_zero_missing_and_declaration_are_distinct(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "app.ts").write_text(
                "export declare function wire(): number;\n"
                "export function zero(): number {\n  return 0;\n}\n"
                "export function missing(): number {\n  return 1;\n}\n",
                encoding="utf-8",
            )
            results = measure(
                root, ["app.ts"], "SF:app.ts\nDA:3,0\nend_of_record\n", ()
            )
        self.assertEqual(
            {row.name: row.status for row in results},
            {
                "wire": CoverageStatus.NOT_APPLICABLE,
                "zero": CoverageStatus.ZERO,
                "missing": CoverageStatus.MISSING,
            },
        )

    def test_summary_separates_plugin_code_and_services(self) -> None:
        files = {
            "plugins/sample/src/galadril_plugins/sample/actions.py": "sample",
            "plugins/survey/src/galadril_plugins/survey/query.py": "survey",
            "plugins/survey/tracker/src/tracker.py": "survey/tracker",
            "platform/ontology/src/query.py": "ontology",
            "services/gateway/src/query.py": "gateway",
        }
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for path in files:
                source = root / path
                source.parent.mkdir(parents=True)
                source.write_text(
                    "def run() -> bool:\n    return True\n", encoding="utf-8"
                )
            rows = measure(root, list(files), "", ())
        self.assertEqual({row.path: row.component for row in rows}, files)

    def test_protocol_declarations_keep_runtime_defaults_measurable(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "ports.py").write_text(
                "from typing import Protocol as Port\n"
                "class Storage(Port):\n"
                "    @property\n"
                "    def capacity(self) -> int: ...\n"
                "    def flush(self) -> bool:\n"
                "        return True\n"
                "class Implementation:\n"
                "    def flush(self) -> None:\n"
                "        pass\n",
                encoding="utf-8",
            )
            results = measure(
                root,
                ["ports.py"],
                "SF:ports.py\nDA:4,1\nDA:6,0\nDA:9,1\nend_of_record\n",
                (),
            )

        self.assertEqual(
            [(row.line, row.name, row.status, row.score) for row in results],
            [
                (4, "capacity", CoverageStatus.NOT_APPLICABLE, None),
                (5, "flush", CoverageStatus.ZERO, 2.0),
                (8, "flush", CoverageStatus.FULL, 1.0),
            ],
        )

    def test_vue_top_level_hits_cannot_cover_an_unexecuted_function(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "Panel.vue").write_text(
                '<script setup lang="ts">\n'
                "function read(): number { return 1; }\n"
                "</script>\n",
                encoding="utf-8",
            )
            results = measure(
                root,
                ["Panel.vue"],
                "SF:Panel.vue\nFN:2,read\nFNDA:0,read\nDA:2,1\nend_of_record\n",
                (),
            )
        [row] = results
        self.assertEqual(row.status, CoverageStatus.ZERO)
        self.assertEqual(row.score, 2.0)

    def test_capture_rejects_non_bazel_and_detects_stale_sources(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "rule.py"
            path.write_text("pass\n", encoding="utf-8")
            source_id = source_fingerprint(root, ["rule.py"])
            events = (
                '{"started":{"uuid":"00000000-0000-4000-8000-000000000001",'
                '"command":"coverage","buildToolVersion":"9.3.0"}}\n'
                '{"finished":{"exitCode":{"code":3}},"lastMessage":true}\n'
            )
            report = root / "raw.dat"
            report.write_text(
                "SF:rule.py\nDA:1,1\nend_of_record\n", encoding="utf-8"
            )
            artifact = root / "artifact"

            with self.assertRaises(ValueError):
                capture(
                    root,
                    ["rule.py"],
                    report,
                    events.replace('"coverage"', '"test"'),
                    source_id,
                    artifact,
                )
            capture(root, ["rule.py"], report, events, source_id, artifact)
            self.assertEqual(
                open_evidence(root, ["rule.py"], artifact)[0].exit_code, 3
            )

            bundled = artifact / "coverage.lcov"
            bundled.write_text("changed", encoding="utf-8")
            with self.assertRaises(ValueError):
                open_evidence(root, ["rule.py"], artifact)
            bundled.write_bytes(report.read_bytes())

            path.write_text("return 3\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                open_evidence(root, ["rule.py"], artifact)

    def test_capture_binds_the_combined_lcov_to_its_bazel_blob(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "rule.py").write_text("pass\n", encoding="utf-8")
            paths = ["rule.py"]
            fingerprint = source_fingerprint(root, paths)
            report = root / "raw.dat"
            payload = b"SF:rule.py\nDA:1,1\nend_of_record\n"
            report.write_bytes(payload)
            digest = sha256(payload).hexdigest()
            size = len(payload)
            different = sha256(payload.replace(b"1,1", b"1,0")).hexdigest()
            base = "bytestream://cache.example/namespace/build"
            blob = f"{base}/blobs/{digest}/{size}"
            cases = (
                ("cas", blob, False, None),
                (
                    "compressed",
                    f"{base}/compressed-blobs/zstd/{digest}/{size}",
                    False,
                    None,
                ),
                ("local", report.as_uri(), False, None),
                (
                    "digest",
                    f"{base}/blobs/{different}/{size}",
                    False,
                    "LCOV does not match",
                ),
                (
                    "size",
                    f"{base}/blobs/{digest}/{size + 1}",
                    False,
                    "LCOV does not match",
                ),
                (
                    "missing-digest",
                    f"{base}/blobs/{size}",
                    False,
                    "Invalid Bazel coverage CAS URI",
                ),
                ("duplicate", blob, True, "Multiple Bazel coverage reports"),
            )
            for name, uri, duplicate, error in cases:
                artifact = root / name
                logs = json.dumps(
                    {
                        "buildToolLogs": {
                            "log": [
                                {"name": "coverage_report.lcov", "uri": uri},
                                {
                                    "name": "baseline_report.lcov",
                                    "uri": f"{base}/blobs/{different}/{size}",
                                },
                            ]
                        }
                    }
                )
                events = (
                    '{"started":{"uuid":"00000000-0000-4000-8000-000000000001",'
                    '"command":"coverage","buildToolVersion":"9.3.0"}}\n'
                    '{"finished":{"exitCode":{"code":0}}}\n'
                    f"{logs}\n"
                    + (f"{logs}\n" if duplicate else "")
                    + '{"id":{"buildMetrics":{}},"lastMessage":true}\n'
                )
                with self.subTest(case=name):
                    if error is None:
                        receipt = capture(
                            root, paths, report, events, fingerprint, artifact
                        )
                        self.assertEqual(receipt.lcov_sha256, digest)
                        self.assertEqual(
                            open_evidence(root, paths, artifact)[1],
                            payload.decode(),
                        )
                    else:
                        with self.assertRaisesRegex(ValueError, error):
                            capture(
                                root,
                                paths,
                                report,
                                events,
                                fingerprint,
                                artifact,
                            )
                        self.assertFalse(artifact.exists())

    def test_vue_diagnostics_use_sfc_line_numbers(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "Panel.vue").write_text(
                '<template>app</template>\n<script setup lang="ts">\n'
                "function read(flag: boolean): number {\n"
                "  if (flag) return 1;\n  return 0;\n}\n</script>\n",
                encoding="utf-8",
            )
            results = measure(
                root,
                ["Panel.vue"],
                "SF:Panel.vue\nFN:3,read\nFNDA:1,read\n"
                "DA:4,1\nDA:5,0\nBRDA:4,0,0,1\nBRDA:4,0,1,0\n"
                "end_of_record\n",
                (),
            )
        self.assertEqual(
            [
                (
                    row.language,
                    row.name,
                    row.line,
                    row.cyclomatic_complexity,
                    row.coverage_percent,
                    row.score,
                )
                for row in results
            ],
            [("vue", "read", 3, 2, 50.0, 2.5)],
        )
        self.assertEqual(
            summarize(results),
            [
                {
                    "language": "vue",
                    "domain": "repository",
                    "component": "repository",
                    "function_count": 1,
                    "measured_count": 1,
                    "coverage_status": {"partial": 1},
                    "complexity_total": 2,
                    "complexity_maximum": 2,
                    "coverage_mean_percent": 50.0,
                    "crap_mean": 2.5,
                    "crap_maximum": 2.5,
                    "crap_at_target": 1,
                    "crap_needs_review": 0,
                    "crap_blocking": 0,
                }
            ],
        )
