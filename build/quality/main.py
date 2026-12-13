"""Run workspace-wide quality checks against an explicit Git and Bazel input set."""

import argparse
import json
import os
import subprocess
import sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from typing import Literal

from check import LANGUAGES, Finding, architecture_violations
from evidence import capture, open_evidence, source_fingerprint
from metrics import findings_for, measure, summarize
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from rust_policy import checked_targets, rust_flags, rust_policy
from tools import tool_command

# These sources are generated or vendored. Keep their producers and contract tests
# under the same checks as other first-party code.
GENERATED = frozenset(
    {
        "platform/document-compiler/src/generated/galadril.document_compiler.v1.rs",
        "platform/ontology/rust/wire/src/block_generated.rs",
        "platform/registry/python/galadril_registry_api/registry_pb2.py",
        "platform/registry/python/galadril_registry_api/registry_pb2.pyi",
        "platform/registry/src/generated/galadril.registry.v1.rs",
        "platform/telemetry/src/generated/contract.rs",
    }
)

NEGATIVE_FIXTURES = frozenset(
    {
        "build/quality/fixtures/documentation_violation.rs",
        "build/quality/fixtures/format_violation.rs",
        "build/quality/fixtures/lint_violation.rs",
        "build/quality/fixtures/type_violation.rs",
    }
)


def source_paths(root: Path) -> list[str]:
    """Collect first-party sources, including untracked additions during iteration."""

    result = subprocess.run(
        [
            "git",
            "-c",
            "core.fsmonitor=false",
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
        ],
        cwd=root,
        check=True,
        stdout=subprocess.PIPE,
    )
    paths = {os.fsdecode(name) for name in result.stdout.split(b"\0") if name}
    return sorted(
        path
        for path in paths
        if Path(path).suffix in {*LANGUAGES, ".pyi"}
        and path not in GENERATED | NEGATIVE_FIXTURES
        and not path.startswith("third_party/hipporag/upstream/")
        and (root / path).is_file()
    )


def _print_warning(message: str) -> None:
    if os.environ.get("GITHUB_ACTIONS") == "true":
        escaped = (
            message.replace("%", "%25")
            .replace("\r", "%0D")
            .replace("\n", "%0A")
        )
        print(f"::warning::{escaped}")
    else:
        print(f"warning: {message}")


def print_findings(
    findings: list[Finding],
    *,
    warn_high_crap: bool = False,
    warn_missing_coverage: bool = False,
) -> bool:
    """Emit diagnostics and apply the selected CRAP severity policy."""

    blocked = False
    for finding in findings:
        location = f"{finding.path}:{finding.line}"
        if warn_high_crap and finding.rule == "crap-block":
            _print_warning(f"{location}: crap-high: {finding.detail}")
        elif warn_missing_coverage and finding.rule == "coverage-missing":
            _print_warning(f"{location}: {finding.rule}: {finding.detail}")
        elif finding.rule == "crap-target":
            print(f"{location}: warning: {finding.rule}: {finding.detail}")
        else:
            print(f"{location}: {finding.rule}: {finding.detail}")
            blocked = True
    return blocked


def _python_command(root: Path, module: str, args: list[str]) -> int:
    return subprocess.run(
        [*tool_command(module), *args], cwd=root, check=False
    ).returncode


def python_sources(paths: list[str]) -> list[str]:
    """Select Python sources for both the mandatory check and its JSON report."""

    return [
        path
        for path in paths
        if path.endswith((".py", ".pyi"))
        and not path.startswith("third_party/hipporag/")
    ]


def basedpyright_command(root: Path, paths: list[str]) -> list[str]:
    """Share the strict project and interpreter between both report formats."""

    root = root.resolve()
    python_paths = [root / name for name in python_sources(paths)]
    if not python_paths:
        raise ValueError("No Python sources in the engineering check")
    if any(not path.resolve().is_relative_to(root) for path in python_paths):
        raise ValueError("Python sources must remain inside the workspace")
    return [
        *tool_command("basedpyright"),
        "--project",
        str(root / "pyproject.toml"),
        "--pythonpath",
        sys.executable,
        *(str(path) for path in python_paths),
    ]


def _check_ruff(root: Path, paths: list[str]) -> bool:
    python_paths = python_sources(paths)
    statuses = [
        _python_command(
            root,
            "ruff",
            ["format", "--no-cache", "--check", "--", *python_paths],
        ),
        _python_command(
            root, "ruff", ["check", "--no-cache", "--", *python_paths]
        ),
    ]
    return any(status != 0 for status in statuses)


def check_python(root: Path, paths: list[str]) -> bool:
    """Run Ruff and strict BasedPyright as blocking checks."""

    ruff_failed = _check_ruff(root, paths)
    typing_result = subprocess.run(
        basedpyright_command(root, paths), cwd=root, check=False
    )
    return ruff_failed or typing_result.returncode != 0


class _Diagnostic(BaseModel):
    model_config = ConfigDict(strict=True)

    severity: Literal["error", "warning", "information"]
    message: str
    file: str | None = None
    rule: str | None = None


class _TypingSummary(BaseModel):
    model_config = ConfigDict(strict=True)

    filesAnalyzed: int = Field(gt=0)
    errorCount: int = Field(ge=0)
    warningCount: int = Field(ge=0)
    informationCount: int = Field(ge=0)


class _TypingReport(BaseModel):
    model_config = ConfigDict(strict=True)

    summary: _TypingSummary
    generalDiagnostics: list[_Diagnostic]


def check_python_ci(root: Path, paths: list[str], output: Path) -> bool:
    """Warn on source diagnostics only, retaining the original strict JSON report."""

    ruff_failed = _check_ruff(root, paths)
    result = subprocess.run(
        [*basedpyright_command(root, paths), "--outputjson"],
        cwd=root,
        capture_output=True,
        check=False,
    )
    output.write_bytes(result.stdout)
    if result.stderr:
        sys.stderr.buffer.write(result.stderr)
    if result.returncode not in (0, 1) or result.stderr.strip():
        print(
            f"BasedPyright execution failed (exit {result.returncode})",
            file=sys.stderr,
        )
        return True

    try:
        report = _TypingReport.model_validate_json(result.stdout)
    except ValidationError as error:
        print(
            f"Invalid BasedPyright report: {error.error_count()} validation errors",
            file=sys.stderr,
        )
        return True

    counts = Counter(
        diagnostic.severity for diagnostic in report.generalDiagnostics
    )
    summary = report.summary
    if (
        counts["error"] != summary.errorCount
        or counts["warning"] != summary.warningCount
        or counts["information"] != summary.informationCount
        or result.returncode != int(summary.errorCount > 0)
    ):
        print(
            "BasedPyright report does not match the execution verdict",
            file=sys.stderr,
        )
        return True

    for diagnostic in report.generalDiagnostics:
        location = f"{diagnostic.file}: " if diagnostic.file else ""
        rule = f" ({diagnostic.rule})" if diagnostic.rule else ""
        warning = f"{location}BasedPyright{rule}: {diagnostic.message}"
        _print_warning(warning)

    return ruff_failed


class Arguments(argparse.Namespace):
    """Provide explicit types for validated command-line arguments."""

    check: str = ""
    lcov: Path | None = None
    artifact: Path | None = None
    events: Path | None = None
    before: str | None = None
    execution_root: list[str]
    output: Path | None = None
    warn_high_crap: bool = False
    warn_missing_coverage: bool = False


def main() -> int:
    """Require a checked-out workspace and a Bazel LCOV report for CRAP."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "check",
        choices=[
            "architecture",
            "rust-targets",
            "rust-flags",
            "python",
            "python-ci",
            "python-diagnostics",
            "python-sources",
            "fingerprint",
            "capture",
            "crap",
        ],
    )
    parser.add_argument("--lcov", type=Path)
    parser.add_argument("--artifact", type=Path)
    parser.add_argument("--events", type=Path)
    parser.add_argument("--before")
    parser.add_argument("--execution-root", action="append", default=[])
    parser.add_argument("--output", type=Path)
    parser.add_argument("--warn-high-crap", action="store_true")
    parser.add_argument("--warn-missing-coverage", action="store_true")
    args = Arguments()
    parser.parse_args(namespace=args)
    if args.warn_high_crap and args.check != "crap":
        parser.error("--warn-high-crap requires the crap check")
    if args.warn_missing_coverage and args.check != "crap":
        parser.error("--warn-missing-coverage requires the crap check")
    root = Path(os.environ["BUILD_WORKSPACE_DIRECTORY"]).resolve()
    if args.check == "rust-flags":
        print("\n".join(rust_flags(root)))
        return 0
    if args.check == "rust-targets":
        if args.artifact is None or args.output is None:
            parser.error(
                "rust-targets requires Bazel query XML and an output path"
            )
        if print_findings(rust_policy(root)):
            return 1
        labels = checked_targets(args.artifact.read_text(encoding="utf-8"))
        args.output.write_text("\n".join(labels) + "\n", encoding="utf-8")
        return 0
    paths = source_paths(root)
    if not paths:
        parser.error("No first-party source files in the workspace")

    if args.check == "python":
        return int(check_python(root, paths))
    if args.check == "python-ci":
        if args.output is None:
            parser.error(
                "python-ci requires --output for the full strict BasedPyright report"
            )
        return int(check_python_ci(root, paths, root / args.output))
    if args.check == "python-sources":
        manifest = "\n".join(python_sources(paths)) + "\n"
        if args.output is None:
            sys.stdout.write(manifest)
        else:
            (root / args.output).write_text(manifest, encoding="utf-8")
        return 0
    if args.check == "python-diagnostics":
        command = [*basedpyright_command(root, paths), "--outputjson"]
        if args.output is None:
            return subprocess.run(command, cwd=root, check=False).returncode
        with (root / args.output).open("wb") as report:
            return subprocess.run(
                command, cwd=root, check=False, stdout=report
            ).returncode
    if args.check == "architecture":
        return int(
            print_findings(
                [
                    finding
                    for path in paths
                    for finding in architecture_violations(
                        path, (root / path).read_text(encoding="utf-8")
                    )
                ]
            )
        )

    if args.check == "fingerprint":
        print(source_fingerprint(root, paths))
        return 0
    if args.artifact is None:
        parser.error(
            f"{args.check} requires --artifact from the Bazel coverage runner"
        )
    if args.check == "capture":
        if args.lcov is None or args.events is None or args.before is None:
            parser.error(
                "capture requires the Bazel LCOV, BEP events and source fingerprint"
            )
        capture(
            root,
            paths,
            root / args.lcov,
            (root / args.events).read_text(encoding="utf-8"),
            args.before,
            root / args.artifact,
            tuple(args.execution_root),
        )
        return 0
    if args.lcov is not None:
        parser.error(
            "CRAP consumes a verified --artifact, containing Bazel LCOV and a receipt"
        )

    receipt, lcov = open_evidence(root, paths, root / args.artifact)
    roots = (root, *(Path(path) for path in receipt.execution_roots))
    metrics = measure(root, paths, lcov, roots)
    if args.output is not None:
        report = {
            "evidence": receipt.model_dump(mode="json"),
            "summary": summarize(metrics),
            "functions": [asdict(metric) for metric in metrics],
        }
        (root / args.output).write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    blocked = print_findings(
        findings_for(metrics),
        warn_high_crap=args.warn_high_crap,
        warn_missing_coverage=args.warn_missing_coverage,
    )
    return int(blocked or receipt.exit_code != 0)


if __name__ == "__main__":
    raise SystemExit(main())
