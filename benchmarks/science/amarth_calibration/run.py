"""Archive complete test-only panels before checking adapter discrepancies."""

import json
import sys
from dataclasses import asdict
from hashlib import sha256
from resource import RUSAGE_SELF, getrusage
from statistics import median

import numpy as np
from eskg.capacity.resources import sample

from science.amarth_calibration.experiment import (
    DIGEST,
    MANIFEST,
    SUPPLEMENT,
    SUPPLEMENT_DIGEST,
    ProtocolV1,
    Trial,
    load,
    run_trial,
)
from science.amarth_calibration.scoring import Summary, summarize
from science.amarth_calibration.verdict import (
    Decision,
    overall,
    panel,
    threshold,
)
from science.evidence import create, publish


def _paired(
    design: ProtocolV1, phase: str, surface: str, trials: list[Trial]
) -> dict[str, float] | None:
    """Bound memory by resampling 50 groups of paired rows at a time."""
    errors: list[tuple[float, float, float, float]] = []
    for trial in trials:
        left, right = trial.amarth.score, trial.official.score
        if left is None or right is None:
            return None
        errors.append(
            (left.mean_error, right.mean_error, left.pehe, right.pehe)
        )
    rng = design.rng(phase, surface, 0, "bootstrap")
    squared = np.square(np.asarray(errors, dtype=np.float64))
    differences: list[tuple[float, float]] = []
    for offset in range(0, design.bootstrap_draws, 50):
        size = min(50, design.bootstrap_draws - offset)
        rows = rng.integers(len(errors), size=(size, len(errors)))
        rmse = np.sqrt(squared[rows].mean(axis=1))
        pairs = rmse[:, ::2] - design.rmse_ratio * rmse[:, 1::2]
        differences.extend(
            (float(pairs.item(i, 0)), float(pairs.item(i, 1)))
            for i in range(size)
        )
    bounds = np.asarray(
        np.quantile(np.asarray(differences), 0.95, axis=0), dtype=np.float64
    )
    return {"mean": float(bounds.item(0)), "pehe": float(bounds.item(1))}


def _median_bias(cells: list[Summary], *, slope: bool) -> float | None:
    biases: list[float] = []
    for cell in cells:
        loss = cell.slope if slope else cell.mean
        if loss.standardized_bias is None or cell.accepted != cell.planned:
            return None
        biases.append(loss.standardized_bias)
    return median(biases)


def _run(phase: str, *, intervals: bool) -> None:
    design = load(intervals=intervals)
    publish(
        "worker.json",
        json.dumps(sample(), sort_keys=True, allow_nan=False).encode("ascii"),
    )
    count = design.replicates[phase]
    publish("protocol.json", MANIFEST.read_bytes())
    report: dict[str, object] = {
        "protocol_sha256": DIGEST,
        "phase": phase,
        "profile": design.profile,
        "split": design.split[phase],
    }
    if intervals:
        publish("intervals.json", SUPPLEMENT.read_bytes())
        report["supplement_sha256"] = SUPPLEMENT_DIGEST
    cells: dict[str, list[Summary]] = {"amarth": [], "official": []}
    discordant = False
    extraction_errors = 0
    criteria: dict[str, Decision] = {}
    for surface in design.surfaces:
        trials: list[Trial] = []
        digest = sha256()
        with create(f"{surface}.jsonl") as stream:
            for index in range(count):
                trial = run_trial(design, phase, surface, index)
                data = (
                    json.dumps(asdict(trial), allow_nan=False) + "\n"
                ).encode("ascii")
                stream.write(data)
                stream.flush()
                digest.update(data)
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
        mismatches = sum(
            v > design.comparison_absolute_tolerance for v in deltas
        )
        changed = sum(t.p_availability_changed for t in trials)
        discordant |= len(deltas) != count or mismatches > 0 or changed > 0
        interval_checks: dict[str, object] = {}
        if intervals:
            compared = [
                t.interval_delta for t in trials if t.interval_delta is not None
            ]
            failures = sum(
                v > design.comparison_absolute_tolerance for v in compared
            )
            discordant |= len(compared) != count or failures > 0
            interval_checks = {
                "max_abs_interval_delta": max(compared, default=None),
                "interval_mismatches": failures,
                "incomplete_interval_pairs": count - len(compared),
            }
        extraction_errors += (
            amarth.inference_failures + direct.inference_failures
        )
        for path_name, cell in (("amarth", amarth), ("official", direct)):
            for key, verdict in panel(phase, surface, cell).items():
                criteria[f"{surface}.{path_name}.{key}"] = verdict
        bounds = _paired(design, phase, surface, trials)
        for target in ("mean", "pehe"):
            bound = bounds[target] if bounds is not None else None
            criteria[f"{surface}.paired.{target}"] = threshold(phase, bound, 0)
        report[surface] = {
            **interval_checks,
            "population_ate": float(surface == "linear"),
            "panel_sha256": digest.hexdigest(),
            "amarth": asdict(amarth),
            "official": asdict(direct),
            "max_abs_delta": max(deltas, default=None),
            "different_p_availability": changed,
            "mismatches": mismatches,
            "paired_upper_95": bounds,
            "generation_ns": sum(t.generation_ns for t in trials),
            "grading_ns": sum(t.grading_ns for t in trials),
        }
    medians = {
        name: {
            "mean": _median_bias(results, slope=False),
            "slope": _median_bias(results, slope=True),
        }
        for name, results in cells.items()
    }
    for path_name, targets in medians.items():
        for target, bias in targets.items():
            decision = threshold(phase, bias, 0.10)
            # On a complete panel None means nonzero bias at zero variance.
            if (
                phase == "calibration"
                and bias is None
                and all(cell.accepted == count for cell in cells[path_name])
            ):
                decision = "fail"
            criteria[f"{path_name}.median_bias.{target}"] = decision
    report["median_absolute_standardized_bias"] = medians
    report["agreement"] = "fail" if discordant else "pass"
    report["calibration"] = {"verdict": overall(criteria), "criteria": criteria}
    report["inference_failures"] = extraction_errors
    report["linux_peak_rss_kib"] = getrusage(RUSAGE_SELF).ru_maxrss
    serialized = json.dumps(report, allow_nan=False, sort_keys=True)
    publish("summary.json", (serialized + "\n").encode("ascii"))
    print(serialized, flush=True)
    if discordant or extraction_errors:
        raise ValueError("Incomplete or discordant replay. See summary.json")


if __name__ == "__main__":
    _, registered_phase, profile = sys.argv
    if profile not in ("v1", "v2") or registered_phase not in (
        "replay",
        "calibration",
    ):
        raise ValueError("Unknown study or phase")
    _run(registered_phase, intervals=profile == "v2")
