"""Archive complete test-only panels before checking adapter discrepancies."""

import json
import os
import sys
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from resource import RUSAGE_SELF, getrusage
from statistics import median

import numpy as np

from science.amarth_calibration.experiment import (
    DIGEST,
    MANIFEST,
    ProtocolV1,
    Trial,
    load,
    run_trial,
)
from science.amarth_calibration.scoring import Summary, summarize


def _paired(
    design: ProtocolV1, phase: str, surface: str, trials: list[Trial]
) -> dict[str, float] | None:
    """Bound memory by resampling 50 groups of paired rows at a time."""
    errors: list[tuple[float, float, float, float]] = []
    for trial in trials:
        left, right = trial.amarth.score, trial.official.score
        if left is None or right is None:
            return None
        errors.append((left.mean_error, right.mean_error, left.pehe, right.pehe))
    rng = design.rng(phase, surface, 0, "bootstrap")
    squared = np.square(np.asarray(errors, dtype=np.float64))
    differences: list[tuple[float, float]] = []
    for offset in range(0, design.bootstrap_draws, 50):
        size = min(50, design.bootstrap_draws - offset)
        rows = rng.integers(len(errors), size=(size, len(errors)))
        rmse = np.sqrt(squared[rows].mean(axis=1))
        pairs = rmse[:, ::2] - design.rmse_ratio * rmse[:, 1::2]
        differences.extend((float(a), float(b)) for a, b in pairs)
    mean, pehe = np.quantile(np.asarray(differences), 0.95, axis=0)
    return {"mean": float(mean), "pehe": float(pehe)}


def _median_bias(cells: list[Summary], *, slope: bool) -> float | None:
    biases: list[float] = []
    for cell in cells:
        loss = cell.slope if slope else cell.mean
        if loss.standardized_bias is None or cell.accepted != cell.planned:
            return None
        biases.append(loss.standardized_bias)
    return median(biases)


def _run(phase: str, output: Path) -> None:
    design = load()
    count = design.replicates[phase]
    (output / "protocol.json").write_bytes(MANIFEST.read_bytes())
    report: dict[str, object] = {"protocol_sha256": DIGEST, "phase": phase}
    cells: dict[str, list[Summary]] = {"amarth": [], "official": []}
    failed = False
    for surface in design.surfaces:
        trials: list[Trial] = []
        path = output / f"{surface}.jsonl"
        with path.open("x", encoding="ascii") as stream:
            for index in range(count):
                trial = run_trial(design, phase, surface, index)
                print(json.dumps(asdict(trial), allow_nan=False), file=stream)
                stream.flush()
                trials.append(trial)
        if len({t.inputs_sha256 for t in trials}) != count:
            raise ValueError("Repeated synthetic panel")
        amarth = summarize([row.amarth for row in trials])
        direct = summarize([row.official for row in trials])
        cells["amarth"].append(amarth)
        cells["official"].append(direct)
        deltas = [
            t.maximum_delta for t in trials if t.maximum_delta is not None
        ]
        mismatches = sum(v > design.comparison_absolute_tolerance for v in deltas)
        changed = sum(t.p_availability_changed for t in trials)
        failed |= len(deltas) != count or mismatches > 0 or changed > 0
        report[surface] = {
            "population_ate": float(surface == "linear"),
            "panel_sha256": sha256(path.read_bytes()).hexdigest(),
            "amarth": asdict(amarth),
            "official": asdict(direct),
            "max_abs_delta": max(deltas, default=None),
            "different_p_availability": changed,
            "mismatches": mismatches,
            "paired_upper_95": _paired(design, phase, surface, trials),
            "generation_ns": sum(t.generation_ns for t in trials),
            "grading_ns": sum(t.grading_ns for t in trials),
        }
    report["median_absolute_standardized_bias"] = {
        name: {
            "mean": _median_bias(results, slope=False),
            "slope": _median_bias(results, slope=True),
        }
        for name, results in cells.items()
    }
    report["linux_peak_rss_kib"] = getrusage(RUSAGE_SELF).ru_maxrss
    serialized = json.dumps(report, allow_nan=False, sort_keys=True)
    (output / "summary.json").write_text(serialized + "\n", encoding="ascii")
    print(serialized, flush=True)
    if failed:
        raise ValueError("Incomplete or discordant paired replay. See summary.json")


if __name__ == "__main__":
    _, registered_phase = sys.argv
    _run(registered_phase, Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"]))
