"""Run workspace-wide quality checks against an explicit Git and Bazel input set."""

import argparse
import json
import os
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path
from typing import NotRequired, TypedDict

from check import LANGUAGES, Finding, architecture_violations
from evidence import capture, open_evidence, source_fingerprint
from metrics import findings_for, measure, summarize
from pydantic import TypeAdapter, ValidationError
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


def print_findings(
    findings: list[Finding], *, advisory_metrics: bool = False
) -> bool:
    """Emit deterministic compiler-style diagnostics and detect blocking findings."""

    warnings = (
        {"crap-target", "crap-block", "coverage-missing"}
        if advisory_metrics
        else {"crap-target"}
    )
    for finding in findings:
        severity = "warning: " if finding.rule in warnings else ""
        print(
            f"{finding.path}:{finding.line}: {severity}{finding.rule}: {finding.detail}"
        )
    return any(finding.rule not in warnings for finding in findings)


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


class _TypingSummary(TypedDict):
    filesAnalyzed: int
    errorCount: int


class _TypingDiagnostic(TypedDict):
    severity: str
    rule: NotRequired[str | None]


class _TypingReport(TypedDict):
    summary: _TypingSummary
    generalDiagnostics: list[_TypingDiagnostic]


_TYPING_REPORT: TypeAdapter[_TypingReport] = TypeAdapter(_TypingReport)


def advisory_typing_succeeded(status: int, output: str) -> bool:
    """Accept only a completed BasedPyright run with rule-based diagnostics."""
    if status not in (0, 1):
        return False
    try:
        report = _TYPING_REPORT.validate_json(output, strict=True)
    except ValidationError:
        return False

    errors = [
        d for d in report["generalDiagnostics"] if d.get("severity") == "error"
    ]
    summary = report["summary"]
    return (
        summary["filesAnalyzed"] > 0
        and summary["errorCount"] == len(errors)
        and status == int(bool(errors))
        and all(d.get("rule") for d in errors)
    )


def check_python(
    root: Path, paths: list[str], *, advisory_typing: bool = False
) -> bool:
    """Run all Python analyzers with locked tools and retain every diagnostic."""

    python_paths = python_sources(paths)
    typing_command = basedpyright_command(root, paths)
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
    if advisory_typing:
        result = subprocess.run(
            [*typing_command, "--outputjson"],
            cwd=root,
            check=False,
            stdout=subprocess.PIPE,
            encoding="utf-8",
        )
        sys.stdout.write(result.stdout)
        statuses.append(
            int(not advisory_typing_succeeded(result.returncode, result.stdout))
        )
    else:
        statuses.append(
            subprocess.run(typing_command, cwd=root, check=False).returncode
        )
    return any(status != 0 for status in statuses)


class Arguments(argparse.Namespace):
    """Provide explicit types for validated command-line arguments."""

    check: str = ""
    lcov: Path | None = None
    artifact: Path | None = None
    events: Path | None = None
    before: str | None = None
    execution_root: list[str]
    output: Path | None = None


def main() -> int:
    """Require a checked-out workspace and a Bazel LCOV report for CRAP."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "check",
        choices=[
            "architecture",
            "python",
            "python-ci",
            "python-diagnostics",
            "python-sources",
            "fingerprint",
            "capture",
            "crap",
            "crap-ci",
        ],
    )
    parser.add_argument("--lcov", type=Path)
    parser.add_argument("--artifact", type=Path)
    parser.add_argument("--events", type=Path)
    parser.add_argument("--before")
    parser.add_argument("--execution-root", action="append", default=[])
    parser.add_argument("--output", type=Path)
    args = Arguments()
    parser.parse_args(namespace=args)
    root = Path(os.environ["BUILD_WORKSPACE_DIRECTORY"]).resolve()
    paths = source_paths(root)
    if not paths:
        parser.error("No first-party source files in the workspace")

    if args.check in {"python", "python-ci"}:
        return int(
            check_python(root, paths, advisory_typing=args.check == "python-ci")
        )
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
    return int(
        print_findings(
            findings_for(metrics), advisory_metrics=args.check == "crap-ci"
        )
        or receipt.exit_code != 0
    )


if __name__ == "__main__":
    raise SystemExit(main())
