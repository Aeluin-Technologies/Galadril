"""Split-register custodian. Seal all decisions before releasing responses."""

import json
import resource
import sys
from dataclasses import dataclass
from statistics import fmean
from time import perf_counter_ns

from eskg.capacity.resources import percentiles, sample
from pydantic import TypeAdapter
from science.allocation.generator import (
    Trial,
    fingerprint,
    generate,
    grade,
    oracle_contrast,
)
from science.cooperation.blind_worker import Choices as Choices
from science.cooperation.blind_worker import freeze_frames
from science.cooperation.custody import coordinates
from science.cooperation.factorial import ARMS, lower_bound, paired
from science.cooperation.projection import Projected
from science.cooperation.seal import NAMES, Block
from science.cooperation.statistics.quality import Record, report
from science.evidence import create, publish
from science.metrics import Comparison
from science.metrics import paired as resample
from science.registers.decisions import choice
from science.registers.estimation import fit

_SEED = 20261228
_FRAME = TypeAdapter(Projected)
_COMPARISONS = TypeAdapter(dict[str, Comparison])


@dataclass(frozen=True, slots=True)
class Finding:
    """One conditional estimate and its direct reference or a refusal."""

    status: str
    estimate: float | None = None
    direct: float | None = None
    amarth_ns: int = 0
    direct_ns: int = 0


def _fit(block: Block, arm: str, responses: tuple[float, ...]) -> Finding:
    if arm in block.refusals:
        return Finding(block.refusals[arm])
    assigned = tuple(choice(p) for p in block.scores[arm])
    try:
        result = fit(assigned, responses)
    except (ArithmeticError, ValueError, RuntimeError, TypeError):
        return Finding("estimation_error")
    return Finding(
        result.status,
        result.amarth,
        result.official,
        result.adapter_ns,
        result.direct_ns,
    )


def freeze(
    trials: tuple[Trial, ...],
) -> tuple[tuple[Block, ...], tuple[Choices, ...]]:
    """Bind the full worker and counterfactual selectors before any fit."""
    return freeze_frames(
        tuple(_FRAME.dump_json(Projected.blind(t.visible)) for t in trials)
    )


def _estimate(
    trials: tuple[Trial, ...], blocks: tuple[Block, ...]
) -> list[dict[str, Finding]]:
    serializer = TypeAdapter(dict[str, Finding])
    estimates: list[dict[str, Finding]] = []
    with create("estimates.jsonl") as stream:
        for index, (trial, block) in enumerate(
            zip(trials, blocks, strict=True)
        ):
            offset = index % len(NAMES)
            order = NAMES[offset:] + NAMES[:offset]
            fits = {k: _fit(block, k, trial.visible.responses) for k in order}
            estimates.append(fits)
            stream.write(serializer.dump_json(fits) + b"\n")
    return estimates


def original_records(
    trials: tuple[Trial, ...],
    blocks: tuple[Block, ...],
    estimates: list[dict[str, Finding]],
) -> list[dict[str, Record]]:
    """Preserve the original signed roster order and grading bytes."""
    rows: list[dict[str, Record]] = []
    with create("grading.jsonl") as stream:
        for i, (trial, block, fits) in enumerate(
            zip(trials, blocks, estimates, strict=True)
        ):
            oracle = oracle_contrast(trial)
            truth = trial.truth
            values = {
                k: Record(
                    truth.effect,
                    truth.assignments,
                    v.estimate,
                    block.scores.get(k),
                    v.status,
                    grade(truth, v.estimate),
                )
                for k, v in fits.items()
            }
            row = {
                "index": i,
                "source": block.source,
                "trial": fingerprint(trial),
                "profile": truth.profile,
                "effect": truth.effect,
                "assigned": truth.assignments,
                "oracle": oracle,
                "losses": {k: v.loss for k, v in values.items()},
            }
            stream.write(json.dumps(row, allow_nan=False).encode() + b"\n")
            rows.append(values)
    return rows


def aggregate(
    rows: list[dict[str, Record]], trials: tuple[Trial, ...]
) -> dict[str, object]:
    """Compute the original signed contrasts without filtering by support."""
    losses = [{name: row[name].loss for name in ARMS} for row in rows]
    gains = [r["matched"].loss - r["AGEL"].loss for r in rows]
    references = {
        label: resample(
            {str(i): r[right].loss for i, r in enumerate(rows)},
            {str(i): r[left].loss for i, r in enumerate(rows)},
            seed=_SEED,
            draws=10_000,
        )
        for label, left, right in (
            ("matched", "matched", "AGEL"),
            ("sampling", "AGEL", "exact"),
            ("challenge_flat", "AGE", "challenge"),
            ("challenge_joint", "AGEL", "challengeL"),
            ("challenge_matched", "challenge", "challengeL"),
        )
    }
    by_profile: dict[str, object] = {}
    for profile in sorted({trial.truth.profile for trial in trials}):
        group = [
            r
            for t, r in zip(trials, rows, strict=True)
            if t.truth.profile == profile
        ]
        by_profile[profile] = {
            "n": len(group),
            "losses": {k: fmean(r[k].loss for r in group) for k in NAMES},
        }
    return {
        "arms": {k: report([r[k] for r in rows]) for k in NAMES},
        "contrasts": _COMPARISONS.dump_python(
            {**paired(losses, seed=_SEED), **references}, mode="json"
        ),
        "matched_lower": lower_bound(gains),
        "profiles": by_profile,
    }


def _evaluate(
    trials: tuple[Trial, ...],
) -> tuple[
    tuple[Block, ...], list[dict[str, Finding]], list[dict[str, Record]]
]:
    blocks, _ = freeze(trials)
    with create("trials.jsonl") as stream:
        serializer = TypeAdapter(Trial)
        for trial in trials:
            stream.write(serializer.dump_json(trial) + b"\n")
    estimates = _estimate(trials, blocks)
    rows = original_records(trials, blocks, estimates)
    return blocks, estimates, rows


def _counters(
    blocks: tuple[Block, ...], before: dict[str, object], start: int
) -> None:
    timings = {
        key: percentiles([b.costs[key] for b in blocks if key in b.costs])
        for key in sorted({k for b in blocks for k in b.costs})
    }
    counters = {
        "before": before,
        "after": sample(),
        "n": len(blocks),
        "duration_ns": perf_counter_ns() - start,
        "challenges": sum(b.challenged for b in blocks),
        "phase_ns": timings,
        "worker_maxrss_kib": resource.getrusage(
            resource.RUSAGE_CHILDREN
        ).ru_maxrss,
    }
    publish("worker.json", json.dumps(counters, allow_nan=False).encode())


def evaluate(
    trials: tuple[Trial, ...],
) -> tuple[
    tuple[Block, ...], list[dict[str, Finding]], list[dict[str, Record]]
]:
    """Run the singleton check without constructing sampling intervals."""
    if len(trials) != 1:
        raise ValueError("Expected the registered singleton")
    start = perf_counter_ns()
    before = sample()
    result = _evaluate(trials)
    _counters(result[0], before, start)
    return result


def main(label: str) -> None:
    """Seal the registered sample once and release synthetic evidence."""
    split, size, key = coordinates(label)
    start = perf_counter_ns()
    before = sample()
    trials = tuple(generate(key, split, i) for i in range(size))
    blocks, estimates, rows = _evaluate(trials)
    report_data = aggregate(rows, trials)
    publish("results.json", json.dumps(report_data, allow_nan=False).encode())
    _counters(blocks, before, start)
    print(split, size, report_data["contrasts"], flush=True)
    if any(b.refusals for b in blocks) or any(
        item.status == "estimation_error"
        for row in estimates
        for item in row.values()
    ):
        raise RuntimeError("Retained incomplete study. Reject qualification.")


if __name__ == "__main__":
    main(sys.argv[1])
