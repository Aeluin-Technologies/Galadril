"""Run Dryer on the production Kotlin source set declared by Bazel."""

from pathlib import Path

from dryer.extract import entries_in_source
from dryer.model import Entry, Span
from dryer.scan import find_duplicates

_MIN_LINES = 4
_MIN_NODES = 20
_THRESHOLD = 0.8


def _location(span: Span) -> str:
    return f"{span.file}:{span.start_line}-{span.end_line}"


def _eligible(path: Path) -> list[Entry]:
    if path.suffix != ".kt":
        raise ValueError(f"Unexpected Kotlin source path {path}")
    name = path.as_posix()
    forms, warning = entries_in_source(
        "kotlin", path.read_text(encoding="utf-8"), name, name
    )
    if warning:
        raise ValueError(f"{name}: {warning}")
    return [
        form
        for form in forms
        if form.end_line - form.start_line + 1 >= _MIN_LINES
        and form.nodes >= _MIN_NODES
    ]


def check(paths: list[Path]) -> int:
    """Return eligible function count or fail on absent evidence or candidate pairs."""
    entries = [entry for path in sorted(paths) for entry in _eligible(path)]
    if not entries:
        raise ValueError("Dryer found no eligible Kotlin functions")
    pairs = find_duplicates(entries, threshold=_THRESHOLD)
    if pairs:
        raise ValueError(
            "\n".join(
                f"Dryer duplicate {pair.score:.3f} {_location(pair.left)} {_location(pair.right)}"
                for pair in pairs
            )
        )
    return len(entries)
