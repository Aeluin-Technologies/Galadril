"""One-way propagation of frozen, coherent LI worlds into Amarth and DoWhy."""

import json
import resource
from dataclasses import dataclass
from time import perf_counter_ns

from eskg.capacity.resources import sample
from pydantic import TypeAdapter
from science.evidence import create, publish
from science.registers.cohorts import ENVIRONMENTS, SUBJECTS
from science.registers.collection import collect
from science.registers.decisions import choice
from science.registers.estimation import fit
from science.registers.flat import Flat, train_flat
from science.registers.grading import responses_for
from science.registers.provider import Provider, train
from science.registers.sensitivity import conditional
from science.registers.triad_metrics import Experiment, compare, fidelity
from science.registers.triad_reader import Evidence, Request, requests
from science.registers.triads import PROFILES, Booking, Panel, booking_panel


@dataclass(frozen=True, slots=True)
class Receipt:
    """Measurements, all point scores and the complete ordered LI stream."""

    booking: Booking
    request: Request
    evidence: Evidence
    scores: dict[str, float]


def _estimate(
    profile: str,
    frames: list[Panel],
    rows: list[Receipt],
    costs: dict[str, object],
) -> list[Experiment]:
    # Freeze all decisions before the first release of responses.
    assignments = {
        name: tuple(choice(r.scores[name]) for r in rows)
        for name in rows[0].scores
    }
    names = tuple(assignments)
    serializer = TypeAdapter(Experiment)
    trials: list[Experiment] = []
    point_ns = sensitivity_ns = 0
    with create(profile + "_trials.jsonl") as stream:
        for i, frame in enumerate(frames):
            window = slice(i * SUBJECTS, (i + 1) * SUBJECTS)
            responses = responses_for(
                tuple(r.request.anchor.pin for r in rows[window]), frame.truth
            )
            offset = i % len(names)
            order = names[offset:] + names[:offset]
            start = perf_counter_ns()
            points = {k: fit(assignments[k][window], responses) for k in order}
            between = perf_counter_ns()
            sensitivity = conditional(
                tuple(r.evidence.draws for r in rows[window]), responses
            )
            point_ns += between - start
            sensitivity_ns += perf_counter_ns() - between
            trial = Experiment(
                i, frame.truth, frame.states, points, sensitivity
            )
            stream.write(serializer.dump_json(trial) + b"\n")
            trials.append(trial)
    costs.update(points_ns=point_ns, sensitivity_ns=sensitivity_ns)
    return trials


def _profile(profile: str, provider: Provider, flat: Flat) -> dict[str, object]:
    started = perf_counter_ns()
    frames = [booking_panel(profile, i) for i in range(ENVIRONMENTS)]
    roster = tuple(row for frame in frames for row in frame.rows)
    scoring = perf_counter_ns()
    items = requests(roster, provider)
    scored = perf_counter_ns()
    controls = tuple(flat.predict(row) for row in roster)
    costs: dict[str, object] = {
        "logistic_ns": scored - scoring,
        "flat_ns": perf_counter_ns() - scored,
    }
    evidence, _ = collect(profile, items, roster, costs)
    serializer = TypeAdapter(Receipt)
    rows: list[Receipt] = []
    with create(profile + "_inputs.jsonl") as stream:
        for record, item, (direct, matched), result in zip(
            roster, items, controls, evidence, strict=True
        ):
            scores = {
                "logistic": item.anchor.probability,
                "direct": direct,
                "matched": matched,
                "sampled": result.frequencies()[0],
                "conditional": result.marginal[0],
                "exact": sum(result.exact[:2]),
            }
            row = Receipt(record, item, result, scores)
            stream.write(serializer.dump_json(row) + b"\n")
            rows.append(row)
    trials = _estimate(profile, frames, rows, costs)
    predictions = {
        name: tuple(r.scores[name] for r in rows) for name in rows[0].scores
    }
    report = compare(profile, trials, predictions)
    report.update(
        fidelity=fidelity(evidence),
        costs=costs,
        elapsed_ns=perf_counter_ns() - started,
    )
    return report


def _run() -> None:
    start = sample()
    before = perf_counter_ns()
    provider = train()
    between = perf_counter_ns()
    flat = train_flat()
    trained = perf_counter_ns()
    publish("model.json", provider.artifact)
    publish("flat.json", TypeAdapter(Flat).dump_json(flat))
    with create("results.jsonl") as summaries:
        for profile in PROFILES:
            result = json.dumps(
                _profile(profile, provider, flat), allow_nan=False
            )
            summaries.write(result.encode() + b"\n")
            print("Completed", profile, flush=True)
    children = resource.getrusage(resource.RUSAGE_CHILDREN)
    counters = {
        "start": start,
        "end": sample(),
        "logistic_training_ns": between - before,
        "flat_training_ns": trained - between,
        "child_cpu_seconds": children.ru_utime + children.ru_stime,
        "largest_child_rss_kib": children.ru_maxrss,
    }
    publish("worker.json", json.dumps(counters, allow_nan=False).encode())


if __name__ == "__main__":
    _run()
