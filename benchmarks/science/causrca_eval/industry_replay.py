"""Private grader for the already exposed causRCA timed diagnosis cases."""

import json
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from statistics import fmean
from tempfile import TemporaryDirectory

from science.causrca import Recording, recordings
from science.causrca_eval import truth
from science.causrca_eval.investigation import BATCHES, Grade, Pair, evaluate
from science.causrca_eval.runner import SYSTEMS, project_prefix
from science.evidence import publish


def _summary(grades: list[Grade]) -> dict[str, int | float | None]:
    precision = [g.ap for g in grades if g.ap is not None]
    return {
        "runs": len(grades),
        "abstentions": len(grades) - len(precision),
        "any_hits": sum(g.any_hit for g in grades),
        "all_hits": sum(g.all_hit for g in grades),
        "official_prec": fmean(g.official_hit for g in grades),
        "official_map": fmean(precision) if precision else None,
    }


def main() -> None:
    """Bind all frozen prefixes to test runs before accessing fault labels."""
    root = Path("benchmarks/science")
    source = (root / "pilot/replay/machine.zip").resolve(strict=True)
    raw = (root / "causrca_eval/diagnoses.jsonl").read_bytes()
    publish("diagnoses.jsonl", raw)
    pairs = [Pair.model_validate_json(line) for line in raw.splitlines()]
    inventory = recordings(source)
    bound: list[tuple[Recording, Pair]] = []
    with TemporaryDirectory() as work:
        for system, (batch, count) in zip(SYSTEMS, BATCHES, strict=True):
            cases = [
                c for c in inventory if c.system == system and c.split == "test"
            ]
            for index, case in zip(range(count), cases, strict=True):
                pair = pairs[len(bound)]
                prefix = Path(work) / f"{batch}-{index}.csv"
                project_prefix(source, case, prefix)
                if (pair.batch, pair.ordinal) != (batch, index) or sha256(
                    prefix.read_bytes()
                ).hexdigest() != pair.prefix_sha256:
                    raise ValueError("case or prefix substitution")
                bound.append((case, pair))
    if len(bound) != len(pairs) or len(bound) != 14:
        raise ValueError("incomplete or duplicated test cohort")

    groups: dict[str, list[Grade]] = {}
    ledger: list[str] = []
    for case, pair in bound:
        actual = truth(source, case.selection)
        for mode, diagnosis in (
            ("autonomous", pair.autonomous),
            ("expert", pair.expert),
        ):
            for k in (1, 3):
                grade = evaluate(actual, diagnosis.ranking, k)
                for cohort in ("all", case.system):
                    groups.setdefault(f"{mode}/{cohort}/{k}", []).append(grade)
                ledger.append(
                    json.dumps(
                        dict(
                            prefix_sha256=pair.prefix_sha256,
                            mode=mode,
                            k=k,
                            scenario=case.scenario,
                            system=case.system,
                            run=case.run,
                            **asdict(grade),
                        )
                    )
                )
    publish("grades.jsonl", ("\n".join(ledger) + "\n").encode())
    summary = {key: _summary(values) for key, values in groups.items()}
    for mode in ("autonomous", "expert"):
        for k, required in ((1, 60), (3, 80)):
            key = f"{mode}/all/{k}"
            grades = groups[key]
            hits = sum(g.any_hit for g in grades)
            summary[key]["meets_descriptive_target"] = (
                100 * hits >= required * len(grades)
            )
            print("exposed HIL regression", key, hits, "/", len(grades))
    publish("recovery.json", json.dumps(summary, sort_keys=True).encode())


if __name__ == "__main__":
    main()
