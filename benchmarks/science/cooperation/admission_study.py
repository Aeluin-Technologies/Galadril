"""Retrospective eligibility and exact verification design risk, grader only."""

import json
import sys
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns

from eskg.capacity.resources import sample
from pydantic import TypeAdapter
from science.allocation.generator import (
    Trial,
    fingerprint,
    generate,
    oracle_contrast,
)
from science.cooperation.admission import Screen, verify_laws
from science.cooperation.audits.risk import Risk, risk
from science.cooperation.custody import coordinates, replication
from science.cooperation.isolation import Panel
from science.cooperation.measurement import Study, reconstruct
from science.cooperation.measurement_gate import BASES, PINS
from science.cooperation.study import Choices, freeze
from science.evidence import create, output_directory, publish

_STUDY = TypeAdapter(Study)
_RISKS = TypeAdapter(dict[str, Risk])
_METHODS = ("hgb", "draws", "exact", "shared")
_PACKETS = {
    "development": "2134c9bd01fcb8be95b909038bc34b9e72e8324cac7b20071c8628a3ecee43b9",
    "validation": "353a700a00a443f5b9272f3600e4bae6e49ed579d7f46b15e236ad1f470359c5",
    "replication": "91673f73f5e32424e8a220015e55c4e047ed27b055a2fc737e246ecaf0e9e5e3",
}


def _line(value: object) -> bytes:
    return json.dumps(value, allow_nan=False).encode() + b"\n"


def _seal(series: str, studies: tuple[Study, ...]) -> None:
    """Only original blind forecasts enter the admission decision."""
    laws = sha256()
    rows: list[bytes] = []
    for index, study in enumerate(studies):
        raw = _STUDY.dump_json(study)
        laws.update(raw + b"\n")
        screens = {
            base: Screen.evaluate(forecast.fields)
            for base, forecast in zip(BASES, study.forecasts, strict=True)
        }
        rows.append(
            _line(
                {
                    "index": index,
                    "source": study.source,
                    "law": sha256(raw).hexdigest(),
                    "agreements": {
                        key: value.agreements for key, value in screens.items()
                    },
                    "passes": {
                        key: value.passes for key, value in screens.items()
                    },
                }
            )
        )
    verify_laws(series, laws.hexdigest())
    publish("masks.jsonl", b"".join(rows))


def _open(
    series: str,
    studies: tuple[Study, ...],
    views: tuple[Choices, ...],
    trials: tuple[Trial, ...],
) -> tuple[Panel, ...]:
    """Rebind every previously disclosed answer and grading fact in order."""
    packet = sha256()
    measured = sha256()
    panels: list[Panel] = []
    grading = sha256()
    for i, (study, view, trial) in enumerate(
        zip(studies, views, trials, strict=True)
    ):
        original = Panel(
            study.source, view, trial.visible.responses, study.frame
        )
        packet.update(original.wire + b"\n")
        panel = Panel(
            study.source, study.scores(), trial.visible.responses, study.frame
        )
        measured.update(panel.wire + b"\n")
        panels.append(panel)
        truth = trial.truth
        grading.update(
            _line(
                {
                    "index": i,
                    "source": study.source,
                    "trial": fingerprint(trial),
                    "profile": truth.profile,
                    "effect": truth.effect,
                    "assigned": truth.assignments,
                    "oracle": oracle_contrast(trial),
                }
            )
        )
    pins = PINS[series]
    pins.require_truth(grading.hexdigest())
    if (
        packet.hexdigest() != pins.packet
        or measured.hexdigest() != _PACKETS[series]
    ):
        raise ValueError("Disclosed response packet has changed")
    return tuple(panels)


def _grade(panels: tuple[Panel, ...], trials: tuple[Trial, ...]) -> None:
    """Evaluate every forecast once. A failed screen references the prior."""
    with create("risk.jsonl") as stream:
        for i, (panel, trial) in enumerate(zip(panels, trials, strict=True)):
            scores = panel.scores
            names = ("prior", *(f"{b}_{m}" for b in BASES for m in _METHODS))
            scores["prior"] = (0.5,) * 24
            first = i % len(names)
            results: dict[str, Risk] = {}
            elapsed: dict[str, int] = {}
            for name in names[first:] + names[:first]:
                start = perf_counter_ns()
                results[name] = risk(
                    scores[name],
                    panel.responses,
                    trial.truth.assignments,
                    trial.truth.effect,
                )
                elapsed[name] = perf_counter_ns() - start
            stream.write(
                _line(
                    {
                        "index": i,
                        "source": panel.source,
                        "risks": _RISKS.dump_python(results, mode="json"),
                        "wall_ns": elapsed,
                    }
                )
            )


def main(series: str) -> None:
    """Reproduce frozen blind evidence before evaluating the six-check design.

    Raises:
        ValueError: A requested series, previous input or result is invalid.
        ArithmeticError: Numerical controls on the exhaustive grader failed.
    """
    if series not in PINS:
        raise ValueError("Unregistered admission series")
    if series == "replication":
        with Path("benchmarks/science/cooperation/replication.seed").open(
            "rb"
        ) as stream:
            split, size, key = replication(stream.read(66))
    else:
        split, size, key = coordinates(
            "100" if series == "development" else series
        )
    before = sample()
    start = perf_counter_ns()
    trials = tuple(generate(key, split, i) for i in range(size))
    blocks, views = freeze(trials)
    studies = tuple(reconstruct(output_directory(), PINS[series], blocks))
    _seal(series, studies)
    panels = _open(series, studies, views, trials)
    prepared = sample()
    preparation = perf_counter_ns() - start
    _grade(panels, trials)
    publish(
        "costs.json",
        _line(
            {
                "start": before,
                "prepared": prepared,
                "after": sample(),
                "shared_wall_ns": preparation,
                "total_wall_ns": perf_counter_ns() - start,
            }
        ),
    )


if __name__ == "__main__":
    main(sys.argv[1])
