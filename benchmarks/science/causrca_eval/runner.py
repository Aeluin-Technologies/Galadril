"""Private offline reference runner with explicitly injected upstream calls."""

import csv
import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from math import isclose, isfinite
from pathlib import Path
from statistics import fmean
from tempfile import TemporaryDirectory

from pydantic import BaseModel, ConfigDict, TypeAdapter

from science.causrca import (
    Recording,
    alias,
    diagnostic_observations,
    recordings,
)
from science.causrca.channels import CHANNELS
from science.causrca_eval import expert_edges, score, truth

_NAMES = {alias(node): node for node in CHANNELS}
_WIRE = {name: "v" + name[1:].zfill(3) for name in _NAMES}
_CHANNEL = {wire: name for name, wire in _WIRE.items()}
_RANK = TypeAdapter(tuple[str, ...])


type _Counters = Callable[[list[str], list[str]], dict[str, int]]
type _Map = Callable[[list[list[str]], list[list[str]], int], float]
type _Graph = Callable[[list[list[int]], list[list[int]]], dict[str, float]]


def _events(source: Path, case: Recording, path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(("time_s", "node", "value", "type"))
        for row in diagnostic_observations(source, case.selection):
            ((key, cell),) = ((k, v) for k, v in row.values if v)
            writer.writerow(
                (
                    row.timestamp,
                    _WIRE[key],
                    cell,
                    CHANNELS[_NAMES[key]],
                )
            )


def _decode(line: bytes) -> tuple[str, ...]:
    ranking = _RANK.validate_json(line)
    if len(set(ranking)) != len(ranking) or not _CHANNEL.keys() >= set(ranking):
        raise ValueError("Invalid reference ranking")
    return tuple(_CHANNEL[wire] for wire in ranking)


def _predict(
    source: Path, cases: list[Recording], worker: Path, expert: bool
) -> list[tuple[str, ...]]:
    with TemporaryDirectory() as work:
        root = Path(work).resolve()
        (root / "worker.py").write_bytes(worker.read_bytes())
        for i, case in enumerate(cases):
            _events(source, case, root / f"case{i:03}.csv")
        if expert:
            with (root / "edges.csv").open(
                "w", encoding="utf-8", newline=""
            ) as stream:
                writer = csv.writer(stream)
                for edge in expert_edges(source, "full"):
                    writer.writerow(
                        (
                            _WIRE[edge.source],
                            _WIRE[edge.target],
                        )
                    )
        prefix = [
            "/usr/bin/sandbox-exec",
            "-D",
            f"INPUTS={root}",
            "-D",
            f"BENCHMARKS={Path(__file__).resolve().parents[2]}",
            "-f",
            str(Path(__file__).with_name("inference.sb")),
            sys.executable,
            "-IB",
        ]
        probe = subprocess.run(
            [
                *prefix,
                "-c",
                "import sys;open(sys.argv[1],'rb')",
                str(source),
            ],
            env={},
            cwd=root,
            capture_output=True,
            timeout=10,
            check=False,
        )
        if probe.returncode != 1 or b"PermissionError" not in probe.stderr:
            raise ValueError("Missing or inconclusive label isolation")
        result = subprocess.run(
            [*prefix, "worker.py"],
            env={},
            cwd=root,
            capture_output=True,
            check=True,
            timeout=60,
        )
        rankings = [_decode(line) for line in result.stdout.splitlines()]
        if len(rankings) != len(cases):
            raise ValueError("Invalid reference output")
        return rankings


def _summary(
    rankings: Sequence[tuple[tuple[str, ...], tuple[str, ...]]],
    counters: _Counters,
    mapk: _Map,
) -> dict[str, float]:
    if not rankings:
        raise ValueError("Missing partition")
    summary: dict[str, float] = {}
    for k in (1, 3, 5):
        hits = 0
        actual: list[list[str]] = []
        guesses: list[list[str]] = []
        apk: list[float] = []
        for targets, predicted in rankings:
            check = score(targets, predicted, k)
            if check.ap is None:
                continue
            actual.append(list(targets))
            guesses.append(list(predicted))
            apk.append(check.ap)
            hit = counters(actual[-1], guesses[-1])[f"in_{k}"]
            if hit != int(check.hit):
                raise ValueError("Unexpected upstream hit convention")
            hits += hit
        if not actual:
            raise ValueError("Undefined MAP for universal abstention")
        mean_ap = float(mapk(actual, guesses, k))
        if not isclose(mean_ap, fmean(apk)):
            raise ValueError("Unexpected upstream MAP convention")
        summary[f"Prec@{k}"] = hits / len(rankings)
        summary[f"MAP@{k}"] = mean_ap
    return summary


class _Prediction(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    channels: tuple[str, ...]
    edges: tuple[tuple[str, str], ...]


def _discovery(source: Path, forecast: _Prediction, graph: _Graph) -> None:
    nodes = forecast.channels
    links = set(forecast.edges)
    if (
        len(set(nodes)) != len(nodes)
        or not nodes
        or not set(nodes) <= _NAMES.keys()
        or len(links) != len(forecast.edges)
        or any(a == b or a not in nodes or b not in nodes for a, b in links)
    ):
        raise ValueError("Invalid binary graph")
    reference = {(e.source, e.target) for e in expert_edges(source, "full")}

    def matrix(edges: set[tuple[str, str]]) -> list[list[int]]:
        return [[int((a, b) in edges) for b in nodes] for a in nodes]

    expected = matrix(reference)
    if not any(map(any, expected)):
        raise ValueError("No reference edges on this subset")
    metrics = graph(matrix(links), expected)
    print(
        json.dumps(
            {
                key: float(v) if isfinite(v) else None
                for key, v in metrics.items()
            },
            allow_nan=False,
        )
    )


def run(
    counters: _Counters,
    mapk: _Map,
    graph: _Graph,
    directory: Path,
) -> None:
    """Compare frozen full-mode predictions against private reference data."""
    if len(sys.argv) not in (2, 3) or (
        len(sys.argv) == 3 and sys.argv[2] != "--graph"
    ):
        raise ValueError("Expected archive path and optionally --graph")
    # The sandbox denies the private temporary tree. The archive reader
    # additionally refuses links in every component before reading bytes.
    source = Path(sys.argv[1]).absolute()
    if sys.platform == "darwin" and source.is_relative_to("/tmp"):
        source = Path("/private/tmp") / source.relative_to("/tmp")
    if ".." in source.parts or not source.is_relative_to("/private/tmp"):
        raise ValueError("Keep protected inputs under /private/tmp")
    if len(sys.argv) == 3:
        body = sys.stdin.buffer.read(1_048_577)
        if len(body) > 1_048_576:
            raise ValueError("Graph exceeds size limit")
        _discovery(source, _Prediction.model_validate_json(body), graph)
        return
    published = directory / "published.csv"
    inventory = recordings(source)
    with published.open(encoding="utf-8") as source_csv:
        baseline = {row["model"]: row for row in csv.DictReader(source_csv)}
    for mode in ("autonomous", "expert"):
        model = (
            "TimeRecency_BaselineUnsupervisedRCA"
            if mode == "autonomous"
            else "CausalPrioTimeRecencyRCA"
        )
        for system in ("coolant", "hydraulics", "probe"):
            cases = [item for item in inventory if item.system == system]
            frozen: dict[Recording, tuple[str, ...]] = {}
            for partition in ("train", "validation", "test"):
                subset = [case for case in cases if case.split == partition]
                ranked = _predict(
                    source, subset, directory / "worker.py", mode == "expert"
                )
                frozen.update(zip(subset, ranked, strict=True))
            for split in ("all", "test"):
                records = [
                    (truth(source, case.selection), frozen[case])
                    for case in cases
                    if split == "all" or case.split == split
                ]
                values = _summary(records, counters, mapk)
                reference = baseline[model]
                matches = (
                    None
                    if split != "all"
                    else all(
                        isclose(v, float(reference[f"exp_{system}_{key}"]))
                        for key, v in values.items()
                    )
                )
                print(
                    json.dumps(
                        dict(
                            system=system,
                            mode=mode,
                            split=split,
                            runs=len(records),
                            abstentions=sum(not pred for _, pred in records),
                            published_match=matches,
                            **values,
                        ),
                        allow_nan=False,
                    )
                )
