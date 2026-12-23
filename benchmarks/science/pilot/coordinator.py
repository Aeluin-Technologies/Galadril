"""Private coordinator for fixed blind, expert and forecast experiments."""

import json
import sys
from collections.abc import Iterator
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

from science import causrca_eval, metrics, rivers
from science.contracts import Edge
from science.pilot.design import Graph, Ranking, Rejected, Trial
from science.pilot.release import release
from science.pilot.windows import catchments, machinery
from science.river_eval import Batch, score


def trials(source: Path, work: Path, mode: str) -> Iterator[Trial]:
    """Accept only registered cohorts with disjoint method job streams."""
    if mode == "discovery":
        return machinery(source, "discovery")
    if mode == "expert":
        return machinery(source, "expert")
    if mode == "autonomous":
        return machinery(source, "autonomous")
    if mode in ("river", "forecast"):
        return catchments(work / "frozen", mode == "forecast")
    raise ValueError("Unknown study")


def _topology(
    source: Path, work: Path, trial: Trial, result: Graph
) -> dict[str, object]:
    names = tuple(dict(trial.training[0].values))
    extras: dict[str, object] = {}
    if ":" in trial.key:
        adj = rivers.labels(source, trial.key)
        actual = tuple(
            Edge(names[j], names[i], 0)
            for i, row in enumerate(adj)
            for j, v in enumerate(row)
            if v
        )
        pairs = {(e.source, e.target) for e in result.edges}
        binary = tuple(
            tuple(float((a, b) in pairs) for a in names) for b in names
        )
        extras["official"] = score(
            work / "model", Batch(predictions=(binary,), labels=(adj,))
        )
    else:
        actual = tuple(
            e
            for e in causrca_eval.expert_edges(source, "full")
            if e.source in names and e.target in names
        )
    diagnostics = metrics.graph(actual, result.edges)
    return dict(
        channels=names,
        edges=[asdict(e) for e in result.edges],
        topology=asdict(diagnostics.topology),
        shd=diagnostics.shd,
        **extras,
    )


def assess(
    source: Path, work: Path, trial: Trial, line: bytes
) -> dict[str, object]:
    """Grade one exact prediction independently of any self-reported score."""
    record: dict[str, object] = dict(
        key=trial.key, task=trial.task, rows=len(trial.training)
    )
    if trial.task == "forecast":
        record.update(channel=trial.channel, order=trial.order)
    if trial.unavailable:
        return dict(record, status="incomplete_input")
    receipt = trial.parse(line)
    record.update(
        input_sha256=receipt.sha256, prediction_sha256=sha256(line).hexdigest()
    )
    result = receipt.prediction
    if isinstance(result, Rejected):
        return dict(record, status="rejected", reason=result.error)
    if isinstance(result, Graph):
        record.update(_topology(source, work, trial, result))
    elif isinstance(result, Ranking):
        truth = causrca_eval.truth(source, trial.key)
        record.update(
            eligible=set(truth) <= set(result.ranking),
            ranking=result.ranking,
            expert_edges=len(trial.expert),
            scores={
                k: asdict(causrca_eval.score(truth, result.ranking, k))
                for k in (1, 3, 5)
            },
        )
    else:
        record.update(
            metrics=asdict(metrics.forecast(trial.targets, result.points)),
            absolute_errors=[
                abs(a - b)
                for a, b in zip(trial.targets, result.points, strict=True)
            ],
        )
    return dict(record, status="measured")


def main(args: list[str]) -> None:
    """Prepare requests or grade a complete ordered frozen stream on stdin."""
    action, mode, cache, folder = args
    if action not in ("prepare", "grade"):
        raise ValueError("Expected prepare or grade")
    source = release(
        "rivers" if mode in ("river", "forecast") else "causrca", Path(cache)
    )
    work = Path(folder)
    results: list[dict[str, object]] = []
    for trial in trials(source, work, mode):
        if action == "prepare":
            if not trial.unavailable:
                sys.stdout.buffer.write(trial.encode() + b"\n")
        else:
            line = (
                b"" if trial.unavailable else sys.stdin.buffer.readline(65537)
            )
            if len(line) > 65536:
                raise ValueError("Oversized response")
            results.append(assess(source, work, trial, line))
    if action == "grade":
        if sys.stdin.buffer.read(1):
            raise ValueError("Extra predictions")
        print(json.dumps(results, sort_keys=True, allow_nan=False, indent=2))


if __name__ == "__main__":
    main(sys.argv[1:])
