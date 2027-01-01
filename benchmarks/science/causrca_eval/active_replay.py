"""Private grader for the sealed, label-free one-question comparison."""

import json
from dataclasses import asdict
from fractions import Fraction
from pathlib import Path

from science.causrca_eval import truth
from science.causrca_eval.active import ACCURACY, encode, plan
from science.causrca_eval.active_grade import summarize
from science.causrca_eval.open_replay import verify
from science.evidence import publish


def main() -> None:
    """Verify every choice and posterior before accessing manipulated sets."""
    root = Path("benchmarks/science")
    source = (root / "pilot/replay/machine.zip").resolve(strict=True)
    package = root / "causrca_eval"
    trials = verify(source, (package / "open_cases.jsonl").read_bytes())
    frozen = (package / "active.jsonl").read_bytes()
    tables = [plan(t.expanded.rivals, t.question) for _, t in trials]
    if len(tables) != 14 or frozen != b"".join(
        encode(t, table) for (_, t), table in zip(trials, tables, strict=True)
    ):
        raise ValueError("Unbound binary forecast")
    publish("active.jsonl", frozen)
    rows = [
        (table, truth(source, case.selection))
        for (case, _), table in zip(trials, tables, strict=True)
    ]
    regimes = {"nominal": ACCURACY, "stress": Fraction(1, 2)}
    summary = {
        label: {k: asdict(v) for k, v in summarize(rows, a).items()}
        for label, a in regimes.items()
    }
    publish("active_summary.json", json.dumps(summary, sort_keys=True).encode())
    lines = [
        json.dumps(
            {
                "prefix": trial.expanded.prefix_sha256,
                "system": case.system,
                "regime": label,
                "policies": {
                    k: asdict(v) for k, v in summarize([row], a).items()
                },
            },
            sort_keys=True,
        )
        for (case, trial), row in zip(trials, rows, strict=True)
        for label, a in regimes.items()
    ]
    publish("active_grades.jsonl", ("\n".join(lines) + "\n").encode())


if __name__ == "__main__":
    main()
