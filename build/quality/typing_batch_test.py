"""Verify that Python typing batches preserve source and report strict findings."""

import io
import sys
import tempfile
import unittest
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from typing_batch import (
    classify,
    collect_counts,
    inference_batch,
    logger_batch,
    main,
    missing_parameters,
    replace_structlog_factory,
)


class TypingBatchTest(unittest.TestCase):
    """Exercise the audit and codemod boundaries."""

    def test_counts_only_owned_paths_and_selected_rules(self) -> None:
        report = """{"generalDiagnostics": [
          {"file": "/checkout/platform/library.py", "rule": "reportAny", "severity": "error"},
          {"file": "/checkout/platform/library.py", "rule": "reportUnknownMemberType", "severity": "error"},
          {"file": "/checkout/third_party/hipporag/graph_reference.py", "rule": "reportAny", "severity": "error"},
          {"file": "/outside/example.py", "rule": "reportAny", "severity": "error"}
        ]}"""
        counts = collect_counts(report, Path("/checkout"))
        self.assertEqual(
            counts,
            {
                "platform/library.py": {
                    "reportAny": 1,
                    "reportUnknownMemberType": 1,
                },
            },
        )

    def test_classification_separates_production_tests_and_tools(self) -> None:
        report = classify(
            {
                "platform/example/src/library.py": Counter({"reportAny": 2}),
                "platform/example/tests/sample.py": Counter({"reportAny": 3}),
                "platform/example/examples/sample.py": Counter(
                    {"reportAny": 1}
                ),
            }
        )
        self.assertEqual(
            report["by_area"],
            {
                "production": {"reportAny": 2},
                "tests": {"reportAny": 3},
                "tools_and_examples": {"reportAny": 1},
            },
        )

    def test_preserves_comments_arguments_and_layout(self) -> None:
        source = """\
import structlog

# Lazy logger used during startup.
logger = structlog.get_logger("app")  # Keep the logger name.
"""
        changed = replace_structlog_factory(source)
        self.assertIn("from structlog.stdlib import get_logger", changed)
        self.assertIn(
            'logger = get_logger("app")  # Keep the logger name.', changed
        )
        self.assertIn("# Lazy logger used during startup.", changed)
        self.assertEqual(replace_structlog_factory(changed), changed)

    def test_leaves_non_factory_uses_and_shadowed_imports_for_review(
        self,
    ) -> None:
        for extra in (
            "context = structlog.contextvars.get_contextvars()",
            "def _factory(structlog: object) -> object:\n    return structlog.get_logger()",
        ):
            with self.subTest(extra=extra):
                source = f"import structlog\nlogger = structlog.get_logger()\n{extra}\n"
                self.assertEqual(replace_structlog_factory(source), source)

    def test_preserves_import_comments_and_avoids_name_collision(self) -> None:
        source = """\
import structlog  # Use configured wrapper.

def _factory(get_logger: object) -> object:
    return structlog.get_logger()
"""
        changed = replace_structlog_factory(source)
        self.assertIn("# Use configured wrapper.", changed)
        self.assertIn("return get_stdlib_logger()", changed)
        self.assertIn(
            "from structlog.stdlib import get_logger as get_stdlib_logger",
            changed,
        )

    def test_preview_and_apply_emit_the_same_patch(self) -> None:
        source = 'import structlog\n\nlogger = structlog.get_logger("app")\n'
        counts = {"app.py": Counter({"reportAny": 2})}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            path = root / "app.py"
            path.write_text(source, encoding="utf-8")
            outputs: list[str] = []
            for apply in (False, True):
                output = io.StringIO()
                with redirect_stdout(output):
                    logger_batch(root, ["app.py"], counts, apply=apply)
                outputs.append(output.getvalue())
                if not apply:
                    self.assertEqual(path.read_text(encoding="utf-8"), source)

            self.assertIn(
                "from structlog.stdlib import get_logger",
                path.read_text(encoding="utf-8"),
            )
            self.assertIn("--- a/app.py", outputs[0])
            self.assertEqual(outputs[0], outputs[1])

    def test_classification_cli_reports_both_snapshots(self) -> None:
        report = '{"generalDiagnostics": []}'
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            before = folder / "before.json"
            after = folder / "after.json"
            before.write_text(report, encoding="utf-8")
            after.write_text(report, encoding="utf-8")
            args = [
                "typing_batch",
                "classify",
                str(before),
                "--report-root",
                str(folder),
                "--after",
                str(after),
            ]
            with patch.object(sys, "argv", args), redirect_stdout(output):
                main()

        self.assertIn('"before": {', output.getvalue())
        self.assertIn('"after": {', output.getvalue())

    def test_preview_handles_an_unterminated_source_line(self) -> None:
        source = 'import structlog\n\nlogger = structlog.get_logger("app")'
        counts = {"app.py": Counter({"reportAny": 1})}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            path = root / "app.py"
            path.write_text(source, encoding="utf-8")
            with redirect_stdout(io.StringIO()) as output:
                logger_batch(root, ["app.py"], counts, apply=True)

            self.assertIn("\\ No newline at end of file\n", output.getvalue())
            self.assertTrue(path.read_text(encoding="utf-8").endswith("\n"))

    def test_inference_applies_only_the_snapshot_it_audited(self) -> None:
        source = "from pathlib import Path\n\ndef read(path):\n    return path.read_text()\n"
        typed = source.replace("read(path)", "read(path: Path)")
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            root, snapshot, candidates = (
                base / name for name in ("current", "original", "inferred")
            )
            for folder in (root, snapshot, candidates):
                folder.mkdir()
                (folder / "sample.py").write_text(source, encoding="utf-8")
            (candidates / "sample.py").write_text(typed, encoding="utf-8")
            current = root / "sample.py"
            report = r"""{"generalDiagnostics": [
              {"file": "/checkout/sample.py", "rule": "reportMissingParameterType",
               "severity": "error", "range": {"start": {"line": 2}},
               "message": "Type annotation is missing for parameter \"path\""},
              {"file": "/checkout/sample.py", "rule": "reportAny", "severity": "error"}
            ]}"""
            missing = missing_parameters(report, Path("/checkout"))
            with redirect_stdout(io.StringIO()) as output:
                stats = inference_batch(
                    root,
                    snapshot,
                    candidates,
                    missing,
                    origin="inferred",
                    apply=True,
                )
                self.assertEqual(stats["accepted"], 1)
                stale = inference_batch(
                    root,
                    snapshot,
                    candidates,
                    missing,
                    origin="inferred",
                    apply=True,
                )
                self.assertEqual(stale["by_status"], {"source_changed": 1})

            self.assertIn("+def read(path: Path):", output.getvalue())
            self.assertIn(
                "def read(path: Path):", current.read_text(encoding="utf-8")
            )

    def test_inference_ignores_candidates_linked_outside_the_snapshot(
        self,
    ) -> None:
        source = "from pathlib import Path\n\ndef read(path):\n    return path.read_text()\n"
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            root, snapshot, candidates = (
                base / name for name in ("current", "original", "inferred")
            )
            for folder in (root, snapshot, candidates):
                folder.mkdir()
            for folder in (root, snapshot):
                (folder / "sample.py").write_text(source, encoding="utf-8")
            outside = base / "outside.py"
            outside.write_text(
                source.replace("read(path)", "read(path: Path)"),
                encoding="utf-8",
            )
            (candidates / "sample.py").symlink_to(outside)

            with redirect_stdout(io.StringIO()) as output:
                stats = inference_batch(
                    root,
                    snapshot,
                    candidates,
                    {"sample.py": {(3, "path")}},
                    origin="inferred",
                    apply=True,
                )

            self.assertEqual(stats["accepted"], 0)
            self.assertEqual(output.getvalue(), "")
            self.assertEqual(
                (root / "sample.py").read_text(encoding="utf-8"), source
            )


if __name__ == "__main__":
    unittest.main()
