"""Budget-matched replay and one separately committed validation replication."""

import json
import subprocess
import sys
from hashlib import file_digest, sha256
from pathlib import Path
from time import perf_counter_ns

from eskg.capacity.resources import sample
from pydantic import TypeAdapter
from science.allocation.generator import Trial, generate, grade
from science.cooperation.axes import BATCHES, EXPERIMENT, GRID, verify_order
from science.cooperation.custody import coordinates, replication
from science.cooperation.factorial import ARMS, paired
from science.cooperation.isolation import Batch, Panel
from science.cooperation.projection import Projected
from science.cooperation.rotation import rotating
from science.cooperation.seal import NAMES
from science.cooperation.statistics.quality import Record, report
from science.cooperation.study import (
    Finding,
    aggregate,
    freeze,
    original_records,
)
from science.evidence import output_directory, publish
from science.metrics import Comparison
from science.metrics import paired as resample

_SEED = 20261228
_PAIRS = TypeAdapter(dict[str, Comparison])
_BATCH = TypeAdapter(Batch)
_FRAME = TypeAdapter(Projected)
_PINS = {
    "development": {
        "flat.json": "8d595a6eee455eeb7a467525b2202f08c502c99cb34dc16dc01154ebe7ea1422",
        "grading.jsonl": "8caea7003f4da178f9a043288e776a519239431cfee3b8d9c947c9e77561438b",
        "model.json": "1eb4ad3d76d6dd0cb293e5d40f35cde919681a9ba2ea4207497a3fa521460956",
        "projected.jsonl": "09d2f6a893dc593fb3ed75ffa904af02f6653a3c119d0e047cab9d1d0f1cb184",
        "receipts.jsonl": "8cab99feef172e0ff0bbe62c4e8206dc3a671dbecc0234e2890a17a7a216c72b",
        "wires.bin": "1a70729848c44f29f2c8b29e0aae2d57b570e4015c8c64f1dfee26386c16c9ba",
    },
    "validation": {
        "flat.json": "8d595a6eee455eeb7a467525b2202f08c502c99cb34dc16dc01154ebe7ea1422",
        "grading.jsonl": "4a5ecc1c320ac8796c2c9d323e90bf82b08eea4c4afd8793ea9b72e6f46bc31b",
        "model.json": "1eb4ad3d76d6dd0cb293e5d40f35cde919681a9ba2ea4207497a3fa521460956",
        "projected.jsonl": "e51beb6b45f34943f2ad8dd076cca0c0850982391987f5e82579bbe622de53f5",
        "receipts.jsonl": "d3b371c2728b6b20fec8a2f0ef4866659dcb1eefbfd4c9ab7286b20f04597fab",
        "wires.bin": "347849c024643a3ef8aa6d11d7f2542846b0b9d1d6b89b6760a45f39d2504278",
    },
}


def _verify(split: str, *, graded: bool) -> None:
    for name, digest in _PINS[split].items():
        if (name == "grading.jsonl") != graded:
            continue
        with (output_directory() / name).open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError(f"Original {name} has changed")


def _seal_replication(*, graded: bool) -> None:
    """Verify fixed surfaces and record independent, previously unseen inputs."""
    names = (
        ("grading.jsonl",)
        if graded
        else (
            "model.json",
            "flat.json",
            "projected.jsonl",
            "decisions.jsonl",
            "receipts.jsonl",
            "wires.bin",
        )
    )
    digests: dict[str, str] = {}
    for name in names:
        with (output_directory() / name).open("rb") as stream:
            digests[name] = file_digest(stream, "sha256").hexdigest()
    if not graded:
        for name in ("model.json", "flat.json"):
            if digests[name] != _PINS["validation"][name]:
                raise ValueError(f"Changed replication surface {name}")
    phase = "grades" if graded else "exposures"
    publish(f"replication-{phase}.json", json.dumps(digests).encode())


def _dispatch(
    panels: tuple[Panel, ...], group: tuple[str, ...], index: int, digest: str
) -> dict[str, Batch]:
    start = perf_counter_ns()
    trace: list[tuple[int, str]] = []

    def record(panel: int, selector: str) -> None:
        trace.append((panel, selector))

    try:
        completed = rotating(panels, group, record=record)
        verify_order(group, len(panels), trace)
        if set(completed) != set(group) or any(
            batch.digest != digest for batch in completed.values()
        ):
            raise ValueError("Changed inputs or roster")
    except (
        ValueError,
        OSError,
        subprocess.SubprocessError,
        RuntimeError,
    ) as exc:
        publish(
            "failure.json",
            json.dumps(
                {
                    "group": group,
                    "reason": type(exc).__name__,
                    "elapsed_ns": perf_counter_ns() - start,
                    "n": len(panels),
                    "packet": digest,
                    "completed": trace,
                }
            ).encode(),
        )
        raise
    publish(f"order-{index}.json", json.dumps(trace).encode())
    return completed


def _execute(panels: tuple[Panel, ...]) -> dict[str, Batch]:
    packet = b"".join(p.wire + b"\n" for p in panels)
    digest = sha256(packet).hexdigest()
    publish("packet.jsonl", packet)
    batches: dict[str, Batch] = {}
    for index, group in enumerate(BATCHES):
        completed = _dispatch(panels, group, index, digest)
        for selector in group:
            batch = completed[selector]
            publish(selector + ".json", _BATCH.dump_json(batch))
            batches[selector] = batch
    return batches


def _grade(
    trials: tuple[Trial, ...],
    panels: tuple[Panel, ...],
    batches: dict[str, Batch],
) -> list[dict[str, Record]]:
    if any(len(batch.results) != len(trials) for batch in batches.values()):
        raise ValueError("Unpaired replies")
    records: list[dict[str, Record]] = []
    for i, (trial, panel) in enumerate(zip(trials, panels, strict=True)):
        scores = panel.scores
        truth = trial.truth
        row = {
            k: Record(
                truth.effect,
                truth.assignments,
                r.estimate,
                scores.get(k),
                r.status,
                grade(truth, r.estimate),
            )
            for k, r in (
                (name, batches[name].results[i]) for name in EXPERIMENT
            )
        }
        records.append(row)
    return records


def _reference(batches: dict[str, Batch]) -> list[dict[str, Finding]]:
    rows: list[dict[str, Finding]] = []
    count = len(batches["matched"].results)
    if any(len(batch.results) != count for batch in batches.values()):
        raise ValueError("Incomplete reference")
    for i in range(count):
        mapped = {k: batches[k].results[i] for k in NAMES}
        offset = i % len(NAMES)
        order = NAMES[offset:] + NAMES[:offset]
        rows.append(
            {
                k: Finding(
                    mapped[k].status,
                    mapped[k].estimate,
                    mapped[k].direct,
                    mapped[k].amarth_ns,
                    mapped[k].direct_ns,
                )
                for k in order
            }
        )
    return rows


def _gain(rows: list[dict[str, Record]], left: str, right: str) -> Comparison:
    return resample(
        {str(i): row[right].loss for i, row in enumerate(rows)},
        {str(i): row[left].loss for i, row in enumerate(rows)},
        seed=_SEED,
        draws=10_000,
    )


def _diagnostics(rows: list[dict[str, Record]]) -> dict[str, object]:
    pairs: dict[str, Comparison] = {}
    for base in GRID:
        for name, left, right in (
            ("add_bridge_and_law", base + "_direct", base + "_flat"),
            ("implementation", base + "_flat", base + "_exact"),
            ("finite_draws", base + "_exact", base + "L"),
            ("pipeline", base, base + "L"),
        ):
            pairs[base + "_" + name] = _gain(rows, left, right)
    fixed = [{k: row["same_" + k].loss for k in ARMS} for row in rows]
    return {
        "arms": {k: report([row[k] for row in rows]) for k in EXPERIMENT},
        "identical_information": _PAIRS.dump_python(
            paired(fixed, seed=_SEED), mode="json"
        ),
        "separate": _PAIRS.dump_python(pairs, mode="json"),
    }


def main(label: str) -> None:
    """Keep replay commitments separate from the independent manual series."""
    repeating = label == "replicate_validation"
    if repeating:
        path = Path("benchmarks/science/cooperation/replication.seed")
        with path.open("rb") as stream:
            split, size, key = replication(stream.read(66))
    else:
        split, size, key = coordinates(label)
    start = perf_counter_ns()
    before = sample()
    trials = tuple(generate(key, split, i) for i in range(size))
    blocks, views = freeze(trials)
    if repeating:
        _seal_replication(graded=False)
    else:
        _verify(split, graded=False)
    panels = tuple(
        Panel(
            b.source,
            v,
            t.visible.responses,
            _FRAME.dump_json(Projected.blind(t.visible)),
        )
        for b, v, t in zip(blocks, views, trials, strict=True)
    )
    prepared = sample()
    preparation = perf_counter_ns() - start
    batches = _execute(panels)
    original = original_records(trials, blocks, _reference(batches))
    if repeating:
        _seal_replication(graded=True)
    else:
        _verify(split, graded=True)
    records = _grade(trials, panels, batches)
    publish(
        "results.json",
        json.dumps(aggregate(original, trials), allow_nan=False).encode(),
    )
    publish(
        "diagnostics.json",
        json.dumps(_diagnostics(records), allow_nan=False).encode(),
    )
    counters = {
        "start": before,
        "prepared": prepared,
        "after": sample(),
        "shared_wall_ns": preparation,
        "total_wall_ns": perf_counter_ns() - start,
        "selectors": {k: b.costs for k, b in batches.items()},
    }
    publish("costs.json", json.dumps(counters, allow_nan=False).encode())
    if any(b.refusals for b in blocks):
        raise RuntimeError("Retained incomplete study. Reject qualification.")


if __name__ == "__main__":
    main(sys.argv[1])
