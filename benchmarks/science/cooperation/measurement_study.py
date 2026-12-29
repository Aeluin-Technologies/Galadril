"""Reconstruct exposed measurement controls with no new statistical release."""

import json
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns

from amarth.trials.assignment import Sensitivity, sensitivity
from eskg.capacity.resources import sample
from pydantic import TypeAdapter
from science.allocation.generator import (
    Trial,
    fingerprint,
    generate,
    grade,
    oracle_contrast,
)
from science.cooperation.custody import coordinates, replication
from science.cooperation.isolation import Batch, Panel
from science.cooperation.measurement import Study, reconstruct
from science.cooperation.measurement_gate import (
    BASES,
    GROUPS,
    PINS,
    Pins,
    verify_schedule,
)
from science.cooperation.rotation import rotating
from science.cooperation.study import freeze
from science.evidence import create, output_directory, publish

_BATCH = TypeAdapter(Batch)
_STUDY = TypeAdapter(Study)
_MOMENTS = TypeAdapter(dict[str, dict[str, Sensitivity]])


def _line(value: object) -> bytes:
    return json.dumps(value, allow_nan=False).encode() + b"\n"


def _prepare(
    trials: tuple[Trial, ...], pins: Pins
) -> tuple[tuple[Study, ...], tuple[Panel, ...]]:
    blocks, views = freeze(trials)
    studies = tuple(reconstruct(output_directory(), pins, blocks))
    with create("commitments.jsonl") as stream, create("laws.jsonl") as archive:
        for study in studies:
            raw = _STUDY.dump_json(study)
            archive.write(raw + b"\n")
            stream.write(_line([study.source, sha256(raw).hexdigest()]))
    original = sha256()
    panels: list[Panel] = []
    for study, view, trial in zip(studies, views, trials, strict=True):
        responses = trial.visible.responses
        original.update(
            Panel(study.source, view, responses, study.frame).wire + b"\n"
        )
        panels.append(
            Panel(study.source, study.scores(), responses, study.frame)
        )
    if original.hexdigest() != pins.packet:
        raise ValueError("Changed original scores, ordering or responses")
    return studies, tuple(panels)


def _execute(panels: tuple[Panel, ...], pins: Pins) -> dict[str, Batch]:
    packet = b"".join(panel.wire + b"\n" for panel in panels)
    publish("packet.jsonl", packet)
    digest = sha256(packet).hexdigest()
    batches: dict[str, Batch] = {}
    for index, group in enumerate(GROUPS):
        trace: list[tuple[int, str]] = []
        start = perf_counter_ns()
        try:
            completed = rotating(
                panels,
                group,
                record=lambda i, name, log=trace: log.append((i, name)),
            )
            verify_schedule(group, len(panels), trace)
            if set(completed) != set(group) or any(
                batch.digest != digest or len(batch.results) != len(panels)
                for batch in completed.values()
            ):
                raise ValueError("Changed inputs or incomplete response")
        except (
            ValueError,
            OSError,
            subprocess.SubprocessError,
            RuntimeError,
        ) as error:
            publish(
                "failure.json",
                _line(
                    {
                        "group": group,
                        "reason": type(error).__name__,
                        "elapsed_ns": perf_counter_ns() - start,
                        "packet": digest,
                        "completed": trace,
                    }
                ),
            )
            raise
        publish(f"order-{index}.json", _line(trace))
        for name in group:
            batch = completed[name]
            publish(name + ".json", _BATCH.dump_json(batch))
            batches[name] = batch
    history = sha256()
    for base in BASES:
        controls = [(base, "hgb"), (base + "L", "draws")]
        if base != "challenge":
            controls.append((base + "_exact", "exact"))
        for legacy, suffix in controls:
            results = batches[base + "_" + suffix].results
            history.update(
                _line(
                    [
                        legacy,
                        [
                            [r.source, r.status, r.estimate, r.direct]
                            for r in results
                        ],
                    ]
                )
            )
    if history.hexdigest() != pins.estimates:
        raise ValueError("Original provider outcomes did not reproduce")
    return batches


def _trace(index: int, study: Study, outcomes: tuple[float, ...]) -> bytes:
    rosters: dict[str, dict[str, object]] = {}
    moments: dict[str, dict[str, Sensitivity]] = {}
    for base, forecast in zip(BASES, study.forecasts, strict=True):
        model = forecast.model
        rosters[base] = {
            "fields": forecast.fields,
            "exact": forecast.exact,
            "fixed": model.fixed,
            "independent": model.independent,
            "shared": model.scores,
            "quality": model.quality,
        }
        if base in ("AGE", "challenge"):
            moments[base] = {
                "exact": sensitivity(((1.0, forecast.exact),), outcomes),
                "shared": sensitivity(model.law, outcomes),
                "product": sensitivity(((1.0, model.scores),), outcomes),
            }
    return _line(
        {
            "index": index,
            "source": study.source,
            "observed": outcomes,
            "rosters": rosters,
            "moments": _MOMENTS.dump_python(moments, mode="json"),
        }
    )


def _grade(
    trials: tuple[Trial, ...],
    studies: tuple[Study, ...],
    batches: dict[str, Batch],
    pins: Pins,
) -> None:
    digest = sha256()
    rows: list[bytes] = []
    for index, (trial, study) in enumerate(zip(trials, studies, strict=True)):
        truth = trial.truth
        row: dict[str, object] = {
            "index": index,
            "source": study.source,
            "trial": fingerprint(trial),
            "profile": truth.profile,
            "effect": truth.effect,
            "assigned": truth.assignments,
            "oracle": oracle_contrast(trial),
        }
        digest.update(_line(row))
        row["losses"] = {
            name: grade(truth, batch.results[index].estimate)
            for name, batch in batches.items()
        }
        rows.append(_line(row))
    pins.require_truth(digest.hexdigest())
    publish("grading.jsonl", b"".join(rows))


def main(series: str) -> None:
    """Retain every selector, its schedule and its full shared preparation cost.

    Raises:
        ValueError: A prior commitment, original response or fit is invalid.
        subprocess.SubprocessError: An isolated peer failed or exceeded its cap.
    """
    pins = PINS[series]
    if series == "replication":
        with Path("benchmarks/science/cooperation/replication.seed").open(
            "rb"
        ) as stream:
            split, size, key = replication(stream.read(66))
    else:
        split, size, key = coordinates(
            "100" if series == "development" else series
        )
    start = perf_counter_ns()
    before = sample()
    trials = tuple(generate(key, split, i) for i in range(size))
    studies, panels = _prepare(trials, pins)
    prepared = sample()
    preparation = perf_counter_ns() - start
    batches = _execute(panels, pins)
    fitted = perf_counter_ns()
    with create("traces.jsonl") as stream:
        for index, (study, panel) in enumerate(
            zip(studies, panels, strict=True)
        ):
            stream.write(_trace(index, study, panel.responses))
    traced = perf_counter_ns()
    _grade(trials, studies, batches, pins)
    publish(
        "costs.json",
        _line(
            {
                "start": before,
                "prepared": prepared,
                "after": sample(),
                "shared_wall_ns": preparation,
                "sensitivity_wall_ns": traced - fitted,
                "total_wall_ns": perf_counter_ns() - start,
                "selectors": {
                    name: batch.costs for name, batch in batches.items()
                },
            }
        ),
    )


if __name__ == "__main__":
    main(sys.argv[1])
