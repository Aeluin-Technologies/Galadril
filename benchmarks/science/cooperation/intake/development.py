"""Development only. Keep the 24-booking experiment and larger feasibility study separate."""

import json
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from importlib.metadata import version
from statistics import fmean

from science.allocation.generator import development_intake, generate
from science.cooperation.intake.equivalence import reference
from science.cooperation.intake.providers import Call, Pair, compare
from science.evidence import create
from tests.static_panel.static_panel import Counts, Score, measure

_KEY = b"public development tests only!!!"


@dataclass(frozen=True)
class Result:
    """One graded call, retaining its paired environment and original evidence."""

    index: int
    units: int
    digest: str
    method: str
    collider: str
    interface: str
    consistent: bool
    call: Call
    score: Score


def _grade(index: int, collider: str, pair: Pair) -> tuple[Result, ...]:
    expected = reference(collider, pair.method)
    return tuple(
        Result(
            index,
            pair.units,
            pair.digest,
            pair.method,
            collider,
            name,
            pair.consistent,
            call,
            measure(
                pair.method,
                expected.matrix,
                call.native if call.status == "ok" else None,
            ),
        )
        for name, call in (("direct", pair.direct), ("wrapper", pair.wrapper))
    )


def _accuracy(rows: list[Counts]) -> dict[str, float | None]:
    correct = sum(c.tp for c in rows)
    predicted = correct + sum(c.fp for c in rows)
    expected = correct + sum(c.fn for c in rows)
    return {
        "precision": correct / predicted if predicted else None,
        "recall": correct / expected,
        "f1": 2 * correct / (predicted + expected),
    }


def _summary(rows: list[Result]) -> str:
    return json.dumps(
        {
            "n": len(rows),
            "status": Counter(row.call.status for row in rows),
            "adjacency": _accuracy([row.score.skeleton for row in rows]),
            "compelled": _accuracy([row.score.marks for row in rows]),
            "unsupported": sum(row.score.unsupported for row in rows),
            "mean_shd": fmean(row.score.shd for row in rows),
            "exact": sum(row.score.shd == 0 for row in rows),
            "warnings": sum(len(row.call.warnings) for row in rows),
            "inconsistent": sum(not row.consistent for row in rows),
            "total_ns": sum(row.call.elapsed_ns for row in rows),
        },
        allow_nan=False,
    )


def main() -> None:
    """Record every paired call before checking integrity across environments."""
    if version("causal-learn") != "0.1.4.8":
        raise ValueError("Unregistered provider")
    groups: dict[tuple[int, str, str, str], list[Result]] = defaultdict(list)
    with create("intake.jsonl") as stream:
        for index in range(100):
            trial = generate(_KEY, "development", index)
            original = trial.visible.baselines
            extended = development_intake(_KEY, index)
            if (
                len(original) != 24
                or len(extended) != 256
                or extended[:24] != original
            ):
                raise ValueError("Intake prefix mismatch")
            pairs = compare(original) + compare(extended)
            for pair in pairs:
                for row in _grade(index, trial.truth.collider, pair):
                    stream.write(
                        (
                            json.dumps(asdict(row), allow_nan=False) + "\n"
                        ).encode()
                    )
                    groups[
                        row.units, row.method, row.collider, row.interface
                    ].append(row)
    for key, rows in sorted(groups.items()):
        print("intake", *key, _summary(rows), flush=True)
    if sum(map(len, groups.values())) != 1200 or any(
        not row.consistent for group in groups.values() for row in group
    ):
        raise ValueError("Incomplete paired replay, inspect intake.jsonl")


if __name__ == "__main__":
    main()
