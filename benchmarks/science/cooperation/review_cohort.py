"""Public reassessment acquisition with a sealed decision and a later grade."""

import json
import subprocess
import sys
from hashlib import file_digest, sha256
from time import perf_counter_ns

from eskg.capacity.resources import sample
from pydantic import TypeAdapter
from science.allocation.generator import Panel as Visible
from science.allocation.generator import (
    Trial,
    fingerprint,
    generate,
    oracle_contrast,
)
from science.cooperation.axes import verify_order
from science.cooperation.isolation import Batch, Panel
from science.cooperation.projection import Projected
from science.cooperation.rotation import rotating
from science.cooperation.seal import NAMES, Block
from science.cooperation.study import freeze
from science.evidence import create, output_directory, publish
from science.files import regular_reader

_VERSION = "amarth/reassessment/v1"
_SIZE = 200
_FRAME = TypeAdapter(Projected)
_ARTIFACTS = (
    "projected.jsonl",
    "decisions.jsonl",
    "model.json",
    "flat.json",
    "linking.json",
    "wires.bin",
    "receipts.jsonl",
)


def coordinates(phase: str, shard: int) -> tuple[bytes, range]:
    """Return one public seed and its contiguous validation-family indices.

    Raises:
        ValueError: The requested phase or shard is outside the frozen design.
    """
    if (
        phase not in ("calibration", "evaluation")
        or type(shard) is not int
        or not 0 <= shard < 8
    ):
        raise ValueError("Invalid reassessment phase or shard")
    key = sha256(f"{_VERSION}/{phase}".encode("ascii")).digest()
    start = _SIZE * shard
    return key, range(start, start + _SIZE)


def fit_panel(
    visible: Visible,
    block: Block,
    views: dict[str, tuple[float, ...]],
) -> Panel:
    """Bind the verified blind projection to the twelve original selectors.

    A provider refusal remains a missing score. The isolated estimator records
    that refusal and the original decision ledger keeps its precise reason.

    Raises:
        ValueError: A score, commitment, refusal or response is inconsistent.
    """
    raw = _FRAME.dump_json(Projected.blind(visible))
    block.verify(sha256(raw).hexdigest())
    scores = {k: views[k] for k in NAMES if k in views}
    if scores != block.scores:
        raise ValueError("Changed original provider scores")
    return Panel(block.source, scores, visible.responses, raw)


def _line(value: object) -> bytes:
    return (
        json.dumps(value, allow_nan=False, separators=(",", ":")).encode()
        + b"\n"
    )


def _digest(name: str) -> str:
    with regular_reader(output_directory() / name) as stream:
        return file_digest(stream, "sha256").hexdigest()


def _review(
    panels: tuple[Panel, ...],
    blocks: tuple[Block, ...],
    batches: dict[str, Batch],
) -> str:
    """Commit only checked estimates and observations, without any Trial."""
    with create("review.jsonl") as stream:
        for i, (panel, block) in enumerate(zip(panels, blocks, strict=True)):
            if panel.projection is None or block.source != panel.source:
                raise ValueError("Missing or displaced decision")
            frame = _FRAME.validate_json(panel.projection, strict=True)
            results: dict[str, object] = {}
            for name in NAMES:
                result = batches[name].results[i]
                if result.source != panel.source:
                    raise ValueError("Unpaired provider result")
                results[name] = {
                    "status": result.status,
                    "estimate": result.estimate,
                    "direct": result.direct,
                    "amarth_ns": result.amarth_ns,
                    "direct_ns": result.direct_ns,
                }
            row = {
                "source": panel.source,
                "mandate": block.mandate,
                "history": block.history,
                "challenged": block.challenged,
                "layout": frame.layout,
                "audits": frame.audits,
                "responses": panel.responses,
                "scores": panel.scores,
                "results": results,
                "costs": block.costs,
            }
            stream.write(_line(row))
    return _digest("review.jsonl")


def _grade(trials: tuple[Trial, ...], panels: tuple[Panel, ...]) -> str:
    """Open assignments only after the decision output has closed."""
    with create("grades.jsonl") as stream:
        for trial, panel in zip(trials, panels, strict=True):
            oracle_contrast(trial)
            truth = trial.truth
            row = {
                "source": panel.source,
                "effect": truth.effect,
                "assignments": truth.assignments,
                "profile": truth.profile,
                "trial": fingerprint(trial),
            }
            stream.write(_line(row))
    return _digest("grades.jsonl")


def main(phase: str, shard: int) -> None:
    """Acquire one shard and publish a manifest after both outputs close.

    The custodian generates the visible and grading records together. Only
    blind frames enter linkage. Outcomes enter fitting after the common
    decision ledger closes. All selectors share one bounded rotation.

    Raises:
        ValueError: Invalid coordinates, evidence, roster or rotation.
        RuntimeError: Provider refusals were preserved and invalidate the run.
        OSError: Artifact or worker access failed.
        subprocess.SubprocessError: A provider failed or exceeded its limit.
    """
    key, indices = coordinates(phase, shard)
    start = perf_counter_ns()
    trace: list[tuple[int, str]] = []
    manifest: dict[str, object] = {
        "version": _VERSION,
        "phase": phase,
        "shard": shard,
        "count": len(indices),
        "start_index": indices.start,
        "stop_index": indices.stop,
        "seed_sha256": sha256(key).hexdigest(),
        "valid": False,
        "start": sample(),
    }

    def record(index: int, name: str) -> None:
        trace.append((index, name))

    try:
        trials = tuple(generate(key, "validation", i) for i in indices)
        blocks, views = freeze(trials)
        panels = tuple(
            fit_panel(t.visible, b, v)
            for t, b, v in zip(trials, blocks, views, strict=True)
        )
        packet = sha256(b"".join(p.wire + b"\n" for p in panels)).hexdigest()
        manifest["packet_sha256"] = packet
        manifest["prepared"] = sample()
        manifest["shared_wall_ns"] = perf_counter_ns() - start
        batches = rotating(panels, NAMES, record=record)
        verify_order(NAMES, len(panels), trace)
        if set(batches) != set(NAMES) or any(
            b.digest != packet or len(b.results) != len(indices)
            for b in batches.values()
        ):
            raise ValueError("Invalid reassessment roster or packet")
        manifest["selectors"] = {k: b.costs for k, b in batches.items()}
        digests = {name: _digest(name) for name in _ARTIFACTS}
        manifest["digests"] = digests
        digests["review.jsonl"] = _review(panels, blocks, batches)
        digests["grades.jsonl"] = _grade(trials, panels)
        if any(b.refusals for b in blocks) or any(
            r.status == "provider_error"
            for batch in batches.values()
            for r in batch.results
        ):
            raise RuntimeError("Retained incomplete reassessment")
        manifest["valid"] = True
    except (
        ValueError,
        RuntimeError,
        OSError,
        subprocess.SubprocessError,
    ) as e:
        manifest["failure"] = type(e).__name__
        manifest["completed"] = trace
        raise
    finally:
        manifest["order_sha256"] = sha256(_line(trace)).hexdigest()
        manifest["after"] = sample()
        manifest["total_wall_ns"] = perf_counter_ns() - start
        publish("manifest.json", _line(manifest))


if __name__ == "__main__":
    phase_arg, shard_arg = sys.argv[1:]
    main(phase_arg, int(shard_arg))
