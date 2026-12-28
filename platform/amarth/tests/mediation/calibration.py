"""Development-only coverage and offset decisions under four binary laws."""

import json
from dataclasses import dataclass
from hashlib import sha256
from math import sqrt
from pathlib import Path
from statistics import fmean
from time import perf_counter_ns

import numpy as np
import pandas as pd
from amarth.experiment import Investigation, Record, Scope
from amarth.mediation.binary import BinaryMediation
from eskg.capacity.resources import percentiles, sample
from science.evidence import create, publish

_COUNT = 8000
_KINDS = ("total", "direct", "indirect")
type _Truth = tuple[float, float, float]


@dataclass(frozen=True)
class _Law:
    repetitions: int
    risks: tuple[float, float, float, float]
    truth: _Truth


_LAWS = (
    _Law(2000, (0.5, 0.5, 0.5, 0.5), (0.0, 0.0, 0.0)),
    _Law(100, (0.5, 0.7, 0.1, 0.7), (0.0, -0.30, 0.30)),
    _Law(100, (0.5, 0.7, 0.17, 0.77), (0.07, -0.23, 0.30)),
    _Law(100, (0.5, 0.7, 0.25, 0.85), (0.15, -0.15, 0.30)),
)


def _plan() -> Investigation:
    return Investigation.model_validate(
        {
            "version": 1,
            "variables": [{"name": n, "feature": f"trial.{n}"} for n in "xmy"],
            "treatment": "x",
            "outcome": "y",
            "control": 0.0,
            "intervention": 1.0,
            "independent_units": ["unit"],
            "max_samples": _COUNT,
            "graphs": [
                {
                    "name": "binary",
                    "edges": [
                        {"source": a, "target": b}
                        for a, b in ("xm", "xy", "my")
                    ],
                    "assumptions": [
                        "randomized_treatment",
                        "consistency",
                        "no_interference",
                        "iid_sampling",
                        "complete_recording",
                        "mediator_exchangeability_given_treatment",
                        "no_treatment_induced_mediator_outcome_confounder",
                        "positive_mediator_support",
                    ],
                }
            ],
        }
    )


def _generate(family: int, index: int, law: _Law) -> tuple[pd.DataFrame, str]:
    seed = np.random.SeedSequence([402642, family, index])
    rng = np.random.Generator(np.random.PCG64(seed))
    x = (rng.random(_COUNT) < 0.5).astype(np.uint8)
    m = (rng.random(_COUNT) < 0.25 + 0.5 * x).astype(np.uint8)
    y = (rng.random(_COUNT) < np.asarray(law.risks)[2 * x + m]).astype(np.uint8)
    rows = np.column_stack((x, m, y))
    return pd.DataFrame(rows, columns=["x", "m", "y"], dtype=float), sha256(
        rows.tobytes()
    ).hexdigest()


def _json(data: object) -> bytes:
    return (json.dumps(data, sort_keys=True, allow_nan=False) + "\n").encode(
        "ascii"
    )


def _grade(
    records: tuple[Record, ...], truth: _Truth
) -> tuple[list[float], bool, bool]:
    identification, *effects, decision = records
    if (
        identification.status != "identified"
        or decision.kind != "offset"
        or decision.detail
        not in ("opposing_interventional_contrasts", "inconclusive_offset")
    ):
        raise ValueError("Incomplete mediation assessment")
    errors: list[float] = []
    covered = True
    for result, kind, expected in zip(effects, _KINDS, truth, strict=True):
        if (
            result.kind != kind
            or result.status != "estimated"
            or result.value is None
            or result.lower is None
            or result.upper is None
        ):
            raise ValueError("Incomplete risk difference")
        errors.append(result.value - expected)
        covered &= result.lower <= expected <= result.upper
    return (
        errors,
        covered,
        decision.detail == "opposing_interventional_contrasts",
    )


def _family(family: int, law: _Law, plan: Investigation) -> dict[str, object]:
    errors, refusals, coverage, offsets = 0, 0, 0, 0
    elapsed: list[int] = []
    losses: list[list[float]] = []
    method = BinaryMediation()
    digest = sha256()
    with create(f"family-{family}.jsonl") as stream:
        for index in range(law.repetitions):
            frame, source = _generate(family, index, law)
            row: dict[str, object] = {"repetition": index, "input": source}
            started = perf_counter_ns()
            try:
                records = method.evaluate(Scope(plan, 1, frame, plan.graphs[0]))
                elapsed.append(perf_counter_ns() - started)
                row["records"] = [r.model_dump() for r in records]
                if len(records) == 1 and records[0].status == "abstained":
                    refusals += 1
                else:
                    loss, covered, detected = _grade(records, law.truth)
                    losses.append(loss)
                    coverage += int(covered)
                    offsets += int(detected)
            except Exception as error:
                row["error"] = type(error).__name__
                errors += 1
            payload = _json(row)
            digest.update(payload)
            stream.write(payload)
    metrics: dict[str, dict[str, float]] = {}
    if losses:
        for i, kind in enumerate(_KINDS):
            column = [loss[i] for loss in losses]
            metrics[kind] = {
                "bias": fmean(column),
                "rmse": sqrt(fmean(e * e for e in column)),
            }
    return {
        "family": family,
        "planned": law.repetitions,
        "accepted": len(losses),
        "errors": errors,
        "refusals": refusals,
        "offsets": offsets,
        "decision_rate": offsets / law.repetitions,
        "joint_coverage_count": coverage,
        "metrics": metrics,
        "method_ns": percentiles(elapsed) if elapsed else None,
        "sha256": digest.hexdigest(),
    }


def _run() -> None:
    plan = _plan()
    protocol = Path(__file__).with_name("README.md").read_bytes()
    publish("protocol.md", protocol)
    publish("plan.json", plan.model_dump_json().encode())
    publish("worker.json", _json(sample()))
    results = [_family(i, law, plan) for i, law in enumerate(_LAWS)]
    publish("worker-after.json", _json(sample()))
    report = _json(
        {"protocol": sha256(protocol).hexdigest(), "results": results}
    )
    publish("summary.json", report)
    print(report.decode("ascii"), flush=True)
    if any(row["errors"] or row["refusals"] for row in results):
        raise ValueError("Incomplete development panel")


if __name__ == "__main__":
    _run()
