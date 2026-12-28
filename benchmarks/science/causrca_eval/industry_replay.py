"""Private grader for the already exposed causRCA timed diagnosis cases."""

import json
from pathlib import Path
from statistics import fmean
from tempfile import TemporaryDirectory

from science.causrca import Recording, recordings
from science.causrca_eval import expert_edges, truth
from science.causrca_eval.check_grades import Assessment, assess, summarize
from science.causrca_eval.checks import CheckPlan
from science.causrca_eval.investigation import (
    BATCHES,
    Grade,
    Pair,
    evaluate,
    freeze_pair,
    plan_check,
)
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
    check_bytes = (root / "causrca_eval/checks.jsonl").read_bytes()
    publish("checks.jsonl", check_bytes)
    plans = check_bytes.splitlines()
    graph = tuple((e.source, e.target) for e in expert_edges(source, "full"))
    print(
        "expert graph rows",
        len(graph),
        "repetitions",
        len(graph) - len(set(graph)),
        "self-loops",
        sum(a == b for a, b in graph),
    )
    inventory = recordings(source)
    replies = root / "pilot/replay/batches"
    bound: list[tuple[Recording, Pair, CheckPlan]] = []
    if len(plans) != 14 or len(pairs) != 14:
        raise ValueError("unexpected number of frozen cases")
    with TemporaryDirectory() as work:
        for system, (batch, count) in zip(SYSTEMS, BATCHES, strict=True):
            cases = [
                c for c in inventory if c.system == system and c.split == "test"
            ]
            baseline = (replies / f"{batch}.out").read_bytes().splitlines()
            expert = (replies / f"{batch + 9}.out").read_bytes().splitlines()
            for index, case, left, right in zip(
                range(count), cases, baseline, expert, strict=True
            ):
                pair = pairs[len(bound)]
                prefix = Path(work) / f"{batch}-{index}.csv"
                project_prefix(source, case, prefix)
                body = prefix.read_bytes()
                plan = plan_check(body, graph)
                if plans[len(bound)] != plan.model_dump_json().encode():
                    raise ValueError("inspection plan substitution")
                if pair != freeze_pair(batch, index, body, left, right):
                    raise ValueError(
                        "diagnosis or worker response substitution"
                    )
                bound.append((case, pair, plan))
    if len(bound) != len(pairs) or len(bound) != 14:
        raise ValueError("incomplete or duplicated test cohort")

    groups: dict[str, list[Grade]] = {}
    ledger: list[str] = []
    checks: dict[str, list[Assessment]] = {}
    check_ledger: list[str] = []
    for case, pair, plan in bound:
        actual = truth(source, case.selection)
        for method, inspection in (
            ("none", None),
            ("expert_first", next(iter(pair.expert.ranking), None)),
            ("minimax", next(iter(plan.checks), None)),
        ):
            assessment = assess(plan, actual, inspection)
            for cohort in ("all", case.system):
                checks.setdefault(f"{method}/{cohort}", []).append(assessment)
            check_ledger.append(
                json.dumps(
                    dict(
                        prefix_sha256=pair.prefix_sha256,
                        system=case.system,
                        scenario=case.scenario,
                        run=case.run,
                        status=plan.status,
                        method=method,
                        inspection=inspection,
                        exact=assessment.exact,
                        channel_recall=assessment.channel_recall,
                        worst_remaining=assessment.worst_remaining,
                        false_rivals=assessment.false_rivals,
                    )
                )
            )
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
                            any_hit=grade.any_hit,
                            all_hit=grade.all_hit,
                            official_hit=grade.official_hit,
                            ap=grade.ap,
                        )
                    )
                )
    publish("check_grades.jsonl", ("\n".join(check_ledger) + "\n").encode())
    results = {key: summarize(values) for key, values in checks.items()}
    for key, result in results.items():
        print(
            "simulated perfect membership",
            key,
            json.dumps(result, sort_keys=True),
        )
    publish("check_summary.json", json.dumps(results, sort_keys=True).encode())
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
