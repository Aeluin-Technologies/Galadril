"""Paired, exploratory linkage ablation with no feedback channel to LI."""

import json
import resource
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from time import perf_counter_ns

from eskg.capacity.resources import percentiles, sample
from pydantic import TypeAdapter
from science.evidence import create, publish
from science.registers.cohorts import (
    ENVIRONMENTS,
    PROFILES,
    SUBJECTS,
    Comparison,
    cohort,
)
from science.registers.decisions import choice, validate_order
from science.registers.estimation import fit
from science.registers.exchange import Evidence, transfer
from science.registers.grading import Trial, grade, responses_for
from science.registers.provider import Provider, Score, train

_BATCH = SUBJECTS * 5


@dataclass(frozen=True)
class Receipt:
    """Preserve both raw predictions and multiplicity of the LI worlds."""

    comparison: Comparison
    score: Score
    evidence: Evidence


def _profile(profile: str, provider: Provider) -> dict[str, object]:
    started = perf_counter_ns()
    frames = [cohort(profile, i) for i in range(ENVIRONMENTS)]
    roster = tuple(record for records, _ in frames for record in records)
    scoring = perf_counter_ns()
    scores = provider.predict(roster)
    scored = perf_counter_ns()
    validate_order(tuple(r.pin() for r in roster), tuple(s.pin for s in scores))
    if len(scores) != ENVIRONMENTS * SUBJECTS or len(
        {s.seed for s in scores}
    ) != len(scores):
        raise ValueError("Missing or repeated booking")
    # Freeze all decisions and archives before opening responses for estimation.
    a = tuple(choice(s.probability) for s in scores)
    groups = [scores[i : i + _BATCH] for i in range(0, len(scores), _BATCH)]
    times: list[int] = []
    evidence: list[Evidence] = []
    size = 0
    with (
        create(profile + ".bin") as archive,
        ThreadPoolExecutor(max_workers=4) as pool,
    ):
        for batch in pool.map(transfer, groups):
            size += archive.write(batch.wire)
            times.append(batch.elapsed_ns)
            evidence.extend(batch.evidence)
    transferred = perf_counter_ns()
    al = tuple(choice(item.frequency) for item in evidence)
    receipt = TypeAdapter(Receipt)
    with create(profile + "_inputs.jsonl") as stream:
        for record, score, row in zip(roster, scores, evidence, strict=True):
            stream.write(receipt.dump_json(Receipt(record, score, row)) + b"\n")

    trials: list[Trial] = []
    serializer = TypeAdapter(Trial)
    with create(profile + "_trials.jsonl") as stream:
        for i, (_, truth) in enumerate(frames):
            window = slice(i * SUBJECTS, (i + 1) * SUBJECTS)
            responses = responses_for(
                tuple(s.pin for s in scores[window]), truth
            )
            flat, sampled = a[window], al[window]
            # Balance which route pays first-use costs. The two providers
            # never receive the true allocation or an alternate fit.
            if i % 2:
                second = fit(sampled, responses)
                first = fit(flat, responses)
            else:
                first = fit(flat, responses)
                second = fit(sampled, responses)
            trial = Trial(i, truth, first, second)
            stream.write(serializer.dump_json(trial) + b"\n")
            trials.append(trial)
    report = grade(profile, trials)
    report.update(
        scoring_ns=scored - scoring,
        transfers_wall_ns=transferred - scored,
        transfer_batch_ns=percentiles(times),
        batch_size=_BATCH,
        archive_bytes=size,
        elapsed_ns=perf_counter_ns() - started,
    )
    return report


def _run() -> None:
    start = sample()
    before = perf_counter_ns()
    provider = train()
    elapsed = perf_counter_ns() - before
    publish("model.json", provider.artifact)
    with create("results.jsonl") as summaries:
        for profile in PROFILES:
            result = json.dumps(_profile(profile, provider), allow_nan=False)
            summaries.write(result.encode() + b"\n")
            print(result, flush=True)
    children = resource.getrusage(resource.RUSAGE_CHILDREN)
    counters = {
        "start": start,
        "end": sample(),
        "training_ns": elapsed,
        "child_cpu_seconds": children.ru_utime + children.ru_stime,
        "largest_child_rss_kib": children.ru_maxrss,
    }
    publish("worker.json", json.dumps(counters, allow_nan=False).encode())


if __name__ == "__main__":
    _run()
