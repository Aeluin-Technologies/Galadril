"""Require exact agreement with every archived industrial control."""

import os
from pathlib import Path
from shutil import copyfile

from science.pilot.diagnostics import control_changes


def main() -> None:
    """Preserve the current reports even when their bytes diverge."""
    package = Path("benchmarks/science/pilot")
    references = (
        package.parent / "causrca_eval/baseline.jsonl",
        package / "results/gcastle-coolant.json",
        package / "results/gcastle-probe.json",
    )
    evidence = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"])
    changed: list[str] = []
    for expected in references:
        actual = package / "replay" / expected.name
        copyfile(actual, evidence / expected.name)
        if actual.read_bytes() != expected.read_bytes():
            control_changes(expected, actual)
            changed.append(expected.name)
    if changed:
        raise ValueError(f"Industrial control differences in {changed}")


if __name__ == "__main__":
    main()
