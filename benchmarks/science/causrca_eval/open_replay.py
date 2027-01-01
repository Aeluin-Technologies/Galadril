"""Private matched grading of a frozen, exploratory open diagnosis profile."""

import json
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

from science.causrca import Recording, recordings
from science.causrca_eval import expert_edges, truth
from science.causrca_eval.check_grades import Assessment, assess, summarize
from science.causrca_eval.investigation import BATCHES, plan_check
from science.causrca_eval.open_cases import Trial, encode, freeze
from science.causrca_eval.open_inspection import Decision, Readings
from science.causrca_eval.runner import SYSTEMS, project_prefix
from science.evidence import publish


def verify(source: Path, frozen: bytes) -> list[tuple[Recording, Trial]]:
    """Rebuild the entire ordered challenge from raw inputs before opening labels."""
    inventory = recordings(source)
    graph = tuple((e.source, e.target) for e in expert_edges(source, "full"))
    trials: list[tuple[Recording, Trial]] = []
    with TemporaryDirectory() as work:
        for system, (_, count) in zip(SYSTEMS, BATCHES, strict=True):
            cases = [
                c for c in inventory if c.system == system and c.split == "test"
            ]
            for index, case in zip(range(count), cases, strict=True):
                path = Path(work) / f"{system}-{index}.csv"
                project_prefix(source, case, path)
                body = path.read_bytes()
                trial = freeze(
                    plan_check(body, graph),
                    plan_check(body, graph, include_redundant=True),
                )
                trials.append((case, trial))
    if len(trials) != 14 or frozen != b"".join(encode(t) for _, t in trials):
        raise ValueError("unbound or incomplete inspection table")
    return trials


def _panels(answer: bool | None) -> Iterator[tuple[str, Readings]]:
    inverse = not answer if answer is not None else None
    yield "faithful", Readings(answer, answer, answer)
    yield "one_error", Readings(inverse, answer, answer)
    yield "single_error_only", Readings(inverse, None, None)
    yield "disagreement", Readings(inverse, answer, None)
    yield "two_errors", Readings(inverse, inverse, answer)


def _metrics(
    decision: Decision,
    actual: tuple[str, ...],
    answer: bool | None,
    readings: Readings,
) -> dict[str, int]:
    exact = tuple(sorted(actual)) in decision.named
    count = len(decision.named)
    review = decision.review
    return {
        "runs": 1,
        "attempted": 3 if answer is not None else 0,
        "returned": sum(x is not None for x in readings),
        "exact": int(exact),
        "wrong_singleton": int(count == 1 and not exact),
        "correct_singleton": int(count == 1 and exact),
        "empty": int(count == 0),
        "ambiguous": int(count > 1),
        "false_sets": count - int(exact),
        "outside": len(decision.outside),
        "determined": int(decision.membership is not None),
        "errors": int(
            decision.membership is not None and decision.membership != answer
        ),
        "correct_review": int(review is not None and actual == (review,)),
        "wrong_review": int(review is not None and actual != (review,)),
    }


def main() -> None:
    """Bind all plans and paired response tables before opening the labels."""
    root = Path("benchmarks/science")
    source = (root / "pilot/replay/machine.zip").resolve(strict=True)
    frozen = (root / "causrca_eval/open_cases.jsonl").read_bytes()
    trials = verify(source, frozen)
    publish("open_cases.jsonl", frozen)
    totals: dict[str, Counter[str]] = {}
    ledger: list[str] = []
    controls: list[tuple[Assessment, Assessment]] = []
    for case, trial in trials:
        actual = truth(source, case.selection)
        original = next(iter(trial.minimal.checks), None)
        controls.append(
            (
                assess(trial.minimal, actual, original),
                assess(trial.expanded, actual, original),
            )
        )
        answer = (
            trial.question in actual if trial.question is not None else None
        )
        table = {r.readings: r for r in trial.responses}
        for schedule, panel in _panels(answer):
            response = table[panel]
            for model, decision in (
                ("minimal", response.minimal),
                ("open", response.expanded),
            ):
                scores = _metrics(decision, actual, answer, panel)
                key = f"{model}/{schedule}"
                totals.setdefault(key, Counter()).update(scores)
                ledger.append(
                    json.dumps(
                        dict(
                            prefix_sha256=trial.minimal.prefix_sha256,
                            system=case.system,
                            scenario=case.scenario,
                            run=case.run,
                            profile=key,
                            panel=panel,
                            follow_up=decision.follow_up,
                            scores=scores,
                        )
                    )
                )
    previous = {
        "minimal": summarize([pair[0] for pair in controls]),
        "expanded": summarize([pair[1] for pair in controls]),
    }
    publish("open_grades.jsonl", ("\n".join(ledger) + "\n").encode())
    summary = json.dumps(
        dict(controls=previous, matched=totals), sort_keys=True
    )
    publish("open_summary.json", summary.encode())
    print("open RCA", summary)


if __name__ == "__main__":
    main()
