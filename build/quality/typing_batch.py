"""Classify BasedPyright diagnostics and prepare reviewed Python typing batches."""

import argparse
import ast
import json
import os
import re
import subprocess
import sys
from collections import Counter
from dataclasses import asdict, replace
from difflib import unified_diff
from pathlib import Path

import libcst as cst
from libcst.metadata import (
    MetadataWrapper,
    QualifiedName,
    QualifiedNameProvider,
)
from libcst.metadata.scope_provider import QualifiedNameSource
from pydantic import BaseModel, Field
from tools import tool_command
from typing_inference import Origin, Proposal, plan_annotations

_DYNAMIC_RULES = frozenset({"reportAny", "reportUnknownMemberType"})


class Position(BaseModel):
    """Use BasedPyright's zero-based diagnostic line."""

    line: int


class DiagnosticRange(BaseModel):
    """Retain the start of a diagnostic for source matching."""

    start: Position


class Diagnostic(BaseModel):
    """Describe the fields used from a single BasedPyright diagnostic."""

    file: Path
    severity: str
    rule: str | None = None
    message: str = ""
    range: DiagnosticRange | None = None


class Report(BaseModel):
    """Read the structured output emitted by the strict analyzer."""

    diagnostics: list[Diagnostic] = Field(alias="generalDiagnostics")


def owned_diagnostics(report: str, root: Path) -> list[tuple[str, Diagnostic]]:
    """Select errors from owned files and normalize the checkout root."""

    issues: list[tuple[str, Diagnostic]] = []
    for diagnostic in Report.model_validate_json(report).diagnostics:
        if diagnostic.severity != "error" or not diagnostic.file.is_relative_to(
            root
        ):
            continue
        path = diagnostic.file.relative_to(root)
        if ".." not in path.parts and path.parts[:1] != ("third_party",):
            issues.append((path.as_posix(), diagnostic))
    return issues


def collect_counts(report: str, root: Path) -> dict[str, Counter[str]]:
    """Group first-party errors by repository-relative file and rule."""

    counts: dict[str, Counter[str]] = {}
    for path, issue in owned_diagnostics(report, root):
        counts.setdefault(path, Counter())[issue.rule or "unclassified"] += 1
    return counts


def diagnostic_signatures(
    report: str, root: Path
) -> Counter[tuple[str, str, str]]:
    """Compare message multiplicities without counting moved source lines."""

    return Counter(
        (path, issue.rule or "unclassified", issue.message)
        for path, issue in owned_diagnostics(report, root)
    )


class LoggerFactory(cst.CSTTransformer):
    """Change only calls that resolve to the imported structlog factory."""

    METADATA_DEPENDENCIES = (QualifiedNameProvider,)

    def __init__(self, binding: str) -> None:
        self.binding = binding
        self.rewrites = 0
        self.expected = {
            QualifiedName("structlog.get_logger", QualifiedNameSource.IMPORT)
        }

    def leave_Call(
        self, original_node: cst.Call, updated_node: cst.Call
    ) -> cst.Call:
        """Preserve arguments and the configuration-dependent lazy logger."""

        callee = original_node.func
        if (
            isinstance(callee, cst.Attribute)
            and isinstance(callee.value, cst.Name)
            and callee.value.value == "structlog"
            and self.get_metadata(QualifiedNameProvider, callee, set())
            == self.expected
            and not (
                callee.lpar
                or callee.rpar
                or callee.value.lpar
                or callee.value.rpar
            )
            and callee.dot.whitespace_before.empty
            and callee.dot.whitespace_after.empty
        ):
            self.rewrites += 1
            return updated_node.with_changes(func=cst.Name(self.binding))
        return updated_node

    def leave_Import(
        self, original_node: cst.Import, updated_node: cst.Import
    ) -> cst.Import | cst.ImportFrom:
        """Keep the original import line, including its trailing comment."""

        first_import = original_node.names[0]
        if (
            len(original_node.names) == 1
            and isinstance(first_import.name, cst.Name)
            and first_import.name.value == "structlog"
            and first_import.asname is None
        ):
            alias = (
                None
                if self.binding == "get_logger"
                else cst.AsName(cst.Name(self.binding))
            )
            return cst.ImportFrom(
                module=cst.Attribute(cst.Name("structlog"), cst.Name("stdlib")),
                semicolon=original_node.semicolon,
                names=[cst.ImportAlias(cst.Name("get_logger"), asname=alias)],
            )
        return updated_node


def replace_structlog_factory(source: str) -> str:
    """Use the typed factory without changing call arguments or comments."""

    binding = next(
        (
            name
            for name in ("get_logger", "get_stdlib_logger")
            if not re.search(rf"(?<!\.)\b{name}\b", source)
        ),
        None,
    )
    if binding is None or "structlog.get_logger" not in source:
        return source

    # Leave shared and conditional imports to review to keep the rewrite local.
    tree = ast.parse(source)
    imports = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        and any(
            name.name == "structlog" and name.asname is None
            for name in node.names
        )
    ]
    if (
        len(imports) != 1
        or imports[0] not in tree.body
        or len(imports[0].names) != 1
    ):
        return source

    uses = sum(
        isinstance(node, ast.Name) and node.id == "structlog"
        for node in ast.walk(tree)
    )
    transform = LoggerFactory(binding)
    changed = MetadataWrapper(cst.parse_module(source)).visit(transform)
    return changed.code if uses == transform.rewrites and uses else source


def format_candidate(root: Path, path: str, source: str) -> str:
    """Sort imports and format in memory, then require a clean Ruff result."""

    command = tool_command("ruff")
    stdin = ["--no-cache", "--stdin-filename", path, "-"]
    for options in (["check", "--fix-only", "--select", "I"], ["format"]):
        source = subprocess.run(
            [*command, *options, *stdin],
            cwd=root,
            input=source,
            text=True,
            stdout=subprocess.PIPE,
            check=True,
        ).stdout
    subprocess.run(
        [*command, "check", *stdin],
        cwd=root,
        input=source,
        text=True,
        stdout=sys.stderr,
        check=True,
    )
    return source


def _regular_python_source(root: Path, relative: Path) -> Path | None:
    """Accept only regular source files with unambiguous Git patch paths."""

    if (
        relative.is_absolute()
        or ".." in relative.parts
        or relative.suffix != ".py"
        or any(
            ord(char) < 32 or ord(char) == 127 for char in relative.as_posix()
        )
    ):
        return None

    path = root / relative
    if path.resolve() != path or not path.is_file():
        return None
    return path


def logger_batch(
    root: Path,
    paths: list[str],
    counts: dict[str, Counter[str]],
    *,
    apply: bool,
) -> None:
    """Produce one reviewable patch for an explicitly selected set of files."""

    changes: list[tuple[Path, str, str]] = []
    for name in sorted(set(paths)):
        path = _regular_python_source(root, Path(name))
        if path is None:
            raise ValueError(
                f"Expected a regular repository-relative Python path: {name}"
            )
        rules = counts.get(name, Counter[str]())
        if not any(rules[rule] for rule in _DYNAMIC_RULES):
            continue

        original = path.read_bytes().decode("utf-8")
        candidate = replace_structlog_factory(original)
        if candidate != original:
            changes.append(
                (path, original, format_candidate(root, name, candidate))
            )

    emit_patch(root, changes, apply=apply)


def emit_patch(
    root: Path, changes: list[tuple[Path, str, str]], *, apply: bool
) -> None:
    """Emit and optionally apply the identical patch as one Git operation."""

    patch: list[str] = []
    for path, original, candidate in changes:
        name = path.relative_to(root)
        for line in unified_diff(
            original.splitlines(keepends=True),
            candidate.splitlines(keepends=True),
            f"a/{name}",
            f"b/{name}",
        ):
            patch.append(
                line
                if line.endswith("\n")
                else f"{line}\n\\ No newline at end of file\n"
            )

    if apply and patch:
        # Git validates every hunk before writing any file in the batch.
        subprocess.run(
            [
                "git",
                "-c",
                "core.fsmonitor=false",
                "apply",
                "--whitespace=nowarn",
                "-",
            ],
            cwd=root,
            input="".join(patch).encode("utf-8"),
            check=True,
        )
    sys.stdout.writelines(patch)


def missing_parameters(
    report: str, root: Path
) -> dict[str, set[tuple[int, str]]]:
    """Select only explicit missing-annotation diagnostics for repair."""

    missing: dict[str, set[tuple[int, str]]] = {}
    for path, issue in owned_diagnostics(report, root):
        if issue.rule != "reportMissingParameterType" or issue.range is None:
            continue
        match = re.fullmatch(
            r'Type annotation is missing for parameter "([^"\n]+)"',
            issue.message,
        )
        if match:
            missing.setdefault(path, set()).add(
                (issue.range.start.line + 1, match[1])
            )
    return missing


def inference_batch(
    root: Path,
    snapshot: Path,
    candidates: Path,
    missing: dict[str, set[tuple[int, str]]],
    *,
    origin: Origin,
    apply: bool,
) -> dict[str, object]:
    """Audit the full snapshot and apply only Ruff-verified plans on matching sources."""

    changes: list[tuple[Path, str, str]] = []
    proposals: dict[str, tuple[Proposal, ...]] = {}
    skipped: dict[str, str] = {}
    files = 0
    snapshot, candidates = snapshot.resolve(), candidates.resolve()
    for entry in sorted(snapshot.rglob("*.py")):
        relative = entry.relative_to(snapshot)
        if relative.parts[0] == "third_party":
            continue
        original = _regular_python_source(snapshot, relative)
        inferred = _regular_python_source(candidates, relative)
        if original is None or inferred is None:
            continue
        files += 1
        before = original.read_bytes().decode("utf-8")
        generated = inferred.read_bytes().decode("utf-8")
        name = relative.as_posix()
        if before == generated and name not in missing:
            continue

        current = _regular_python_source(root, relative)
        try:
            plan = plan_annotations(
                before, generated, missing.get(name, set()), origin=origin
            )
        except (SyntaxError, ValueError) as error:
            skipped[name] = str(error)
            continue
        proposals[name] = plan.proposals
        if before == plan.source:
            continue
        if current is None or current.read_bytes().decode("utf-8") != before:
            proposals[name] = reject_accepted(plan.proposals, "source_changed")
            continue
        try:
            formatted = format_candidate(root, name, plan.source)
        except subprocess.CalledProcessError:
            proposals[name] = reject_accepted(plan.proposals, "ruff_rejected")
            continue
        changes.append((current, before, formatted))

    emit_patch(root, changes, apply=apply)
    totals = Counter(
        proposal.status for plan in proposals.values() for proposal in plan
    )
    return {
        "origin": origin,
        "files_examined": files,
        "proposed": totals.total(),
        "accepted": totals["accepted"],
        "rejected": totals.total() - totals["accepted"],
        "by_status": totals,
        "by_evidence": Counter(
            proposal.evidence
            for plan in proposals.values()
            for proposal in plan
        ),
        "skipped_files": skipped,
        "proposals": {
            path: [asdict(proposal) for proposal in items]
            for path, items in proposals.items()
        },
    }


def reject_accepted(
    proposals: tuple[Proposal, ...], reason: str
) -> tuple[Proposal, ...]:
    """Report validation failures without obscuring prior rejection reasons."""

    return tuple(
        replace(proposal, status=reason)
        if proposal.status == "accepted"
        else proposal
        for proposal in proposals
    )


def classify(counts: dict[str, Counter[str]]) -> dict[str, object]:
    """Summarize diagnostics without reducing the file and rule detail."""

    totals: Counter[str] = Counter()
    areas: dict[str, Counter[str]] = {}
    for name, rules in counts.items():
        path = Path(name)
        if (
            set(path.parts) & {"tests", "fixtures", "testing"}
            or path.name.startswith("test_")
            or path.name.endswith(("_test.py", "_test.pyi"))
        ):
            area = "tests"
        elif path.parts[0] == "build" or set(path.parts) & {
            "examples",
            "scripts",
            "benchmarks",
        }:
            area = "tools_and_examples"
        else:
            area = "production"
        areas.setdefault(area, Counter()).update(rules)
        totals.update(rules)
    return {
        "total": totals.total(),
        "by_rule": totals,
        "by_file": counts,
        "by_area": areas,
    }


class Arguments(argparse.Namespace):
    """Retain types for the command-line inputs."""

    mode: str = ""
    report: Path = Path()
    report_root: Path = Path()
    after: Path | None = None
    after_root: Path | None = None
    apply: bool = False
    snapshot: Path | None = None
    candidates: Path | None = None
    stats: Path | None = None
    origin: Origin = "inferred"
    paths: list[str]


def main() -> None:
    """Classify one report, compare two reports, or prepare a dry-run patch."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("classify", "structlog", "inference"))
    parser.add_argument("report", type=Path)
    parser.add_argument("--report-root", required=True, type=Path)
    parser.add_argument("--after", type=Path)
    parser.add_argument("--after-root", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--path", dest="paths", default=[], action="append")
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--candidates", type=Path)
    parser.add_argument("--stats", type=Path)
    parser.add_argument(
        "--origin", choices=("inferred", "observed"), default="inferred"
    )
    args = Arguments()
    parser.parse_args(namespace=args)
    report = args.report.read_text(encoding="utf-8")
    root = Path(
        os.environ.get("BUILD_WORKSPACE_DIRECTORY", Path.cwd())
    ).resolve()
    if args.mode == "inference":
        if (
            args.snapshot is None
            or args.candidates is None
            or args.stats is None
        ):
            parser.error("Inference needs --snapshot, --candidates and --stats")
        if args.apply and args.origin == "observed":
            parser.error("Observed annotations can only be audited")
        stats = inference_batch(
            root,
            args.snapshot,
            args.candidates,
            missing_parameters(report, args.report_root),
            origin=args.origin,
            apply=args.apply,
        )
        args.stats.write_text(
            json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return

    counts = collect_counts(report, args.report_root)

    if args.mode == "structlog":
        if (
            not args.paths
            or args.after is not None
            or args.after_root is not None
        ):
            parser.error(
                "The structlog batch needs explicit --path values and a single report"
            )
        logger_batch(root, args.paths, counts, apply=args.apply)
        return

    if (
        args.apply
        or args.paths
        or (args.after_root is not None and args.after is None)
    ):
        parser.error("Classification accepts reports only")
    summary = classify(counts)
    if args.after is not None:
        after_report = args.after.read_text(encoding="utf-8")
        after_root = args.after_root or args.report_root
        before_signatures = diagnostic_signatures(report, args.report_root)
        after_signatures = diagnostic_signatures(after_report, after_root)
        summary = {
            "before": summary,
            "after": classify(collect_counts(after_report, after_root)),
            "resolved": (before_signatures - after_signatures).total(),
            "introduced": (after_signatures - before_signatures).total(),
        }
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
