"""Custodial analysis of one committed public reassessment stage."""

import json
import sys
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from statistics import fmean
from time import perf_counter_ns

from amarth.reassessment.calibration import Calibration
from eskg.capacity.resources import percentiles, sample
from science.cooperation.factorial import lower_bound
from science.cooperation.review_routing import (
    Pair,
    Trace,
    decode,
    describe,
    observations,
    qualify,
    records,
    replay,
)
from science.cooperation.review_summary import summarize
from science.cooperation.seal import NAMES
from science.cooperation.statistics.quality import Record
from science.evidence import publish


def _bytes(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, allow_nan=False).encode()


def _seal(
    panels: tuple[Pair, ...],
    policy: Calibration,
) -> tuple[tuple[Trace, ...], dict[str, object]]:
    times: list[int] = []
    traces: list[Trace] = []
    for panel, _ in panels:
        start = perf_counter_ns()
        trace = replay(panel, policy)
        times.append(perf_counter_ns() - start)
        traces.append(trace)
    log = b"".join(_bytes(asdict(trace)) + b"\n" for trace in traces)
    publish("paths.jsonl", log)
    return tuple(traces), {
        "trace_sha256": sha256(log).hexdigest(),
        "lazy_ns": percentiles(times),
        "wall_ns": sum(times),
        "adapter_ns": sum(t.adapter_ns for t in traces),
        "direct_ns": sum(t.direct_ns for t in traces),
        "calls": sum(len(t.calls) for t in traces),
        "charges": sum(t.charged for t in traces),
        "states": dict(Counter(t.state for t in traces)),
        "requests": dict(Counter(t.calls[-1] for t in traces)),
    }


def _grade(
    panels: tuple[Pair, ...], traces: tuple[Trace, ...]
) -> dict[str, object]:
    arms: dict[str, list[Record]] = {
        name: [] for name in (*NAMES, "selective", "flat_fallback")
    }
    costs: dict[str, list[int]] = {name: [] for name in arms}
    for (panel, grade), trace in zip(panels, traces, strict=True):
        if panel.source != trace.source:
            raise ValueError("Displaced path")
        rows = records(panel, grade)
        rows["selective"] = rows[trace.selected]
        rows["flat_fallback"] = (
            rows["challenge"]
            if rows["challenge"].estimate is not None
            else rows["A"]
        )
        for name, row in rows.items():
            arms[name].append(row)
            path = (name,)
            if name == "selective":
                path = trace.calls
            if name == "flat_fallback":
                path = ("A", "challenge")
            costs[name].append(
                sum(
                    panel.costs["AGEL" if k == "exact" else k]
                    + panel.results[k].amarth_ns
                    for k in path
                )
            )
    report = summarize(
        arms,
        tuple(g.profile for _, g in panels),
        tuple(p.responses for p, _ in panels),
    )
    reference = [
        a.loss - b.loss
        for a, b in zip(arms["matched"], arms["AGEL"], strict=True)
    ]
    return {
        **report,
        "historical_design": {
            "gain": fmean(reference),
            "lower95": lower_bound(reference),
        },
        "charged_components_ns": {
            k: {**percentiles(v), "sum": sum(v)} for k, v in costs.items()
        },
        "shared_context_ns": sum(
            panel.costs["context"] for panel, _ in panels
        ),
    }


def analyze(
    panels: tuple[Pair, ...], policy: Calibration
) -> dict[str, object]:
    """Seal the realized calls before grading the held-out public sample."""
    traces, resources = _seal(panels, policy)
    return {**_grade(panels, traces), "replay": resources}


def main(phase: str) -> None:
    """Calibrate once, or seal all lazy decisions before evaluation summaries.

    The launcher checks acquisition identities and passes only the selected
    phase. Evaluation reconstitutes the calibration from frozen contrasts.
    A receiver must check the output certificate against the calibration run.

    Raises:
        ValueError: Invalid stage, envelope, evaluation or provider evidence.
        OSError: An input or a single-assignment output is unavailable.
    """
    if phase not in ("calibrate", "evaluate"):
        raise ValueError("Unregistered phase")
    before = sample()
    path = Path(f"benchmarks/science/cooperation/review_{phase}.input")
    with path.open("rb") as stream:
        raw = stream.read(40 * 1024**2 + 1)
    panels, previous = decode(raw, phase)
    contrasts = observations(panels) if previous is None else previous
    policy = qualify(contrasts)
    certificate = describe(policy, contrasts)
    publish("certificate.json", certificate)
    if previous is None:
        publish("observations.json", contrasts)
    else:
        publish("evaluation.json", _bytes(analyze(panels, policy)))
    publish(
        "stage.json",
        _bytes(
            {
                "phase": phase,
                "start": before,
                "finish": sample(),
                "input_sha256": sha256(raw).hexdigest(),
                "certificate_sha256": sha256(certificate).hexdigest(),
            }
        ),
    )


if __name__ == "__main__":
    main(sys.argv[1])
