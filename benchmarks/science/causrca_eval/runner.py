"""Private offline reference runner with explicitly injected upstream calls."""

import csv
import json
import subprocess
import sys
from collections.abc import Callable, Iterator, Sequence
from decimal import Decimal
from hashlib import sha256
from io import BytesIO, TextIOWrapper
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
from science.causrca.reader import changes
from science.causrca_eval import expert_edges, score, truth
from science.files import exclusive_writer, regular_reader

_NAMES = {alias(node): node for node in CHANNELS}
_WIRE = {name: "v" + name[1:].zfill(3) for name in _NAMES}
_CHANNEL = {wire: name for name, wire in _WIRE.items()}
_RANK = TypeAdapter(tuple[str, ...])


type _Counters = Callable[[list[str], list[str]], dict[str, int]]
type _Map = Callable[[list[list[str]], list[list[str]], int], float]
type _Graph = Callable[[list[list[int]], list[list[int]]], dict[str, float]]


def project_prefix(source: Path, case: Recording, path: Path) -> None:
    """Write the anonymous inclusive prefix in the official worker format."""
    with (
        exclusive_writer(path) as raw,
        TextIOWrapper(raw, encoding="utf-8", newline="") as stream,
    ):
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


def projected_changes(
    prefix: bytes,
) -> Iterator[tuple[Decimal, str, str | Decimal]]:
    """Read typed updates from a worker prefix through the source validator."""
    names = {wire: _NAMES[key] for wire, key in _CHANNEL.items()}
    for row in changes(BytesIO(prefix), wire_names=names):
        ((key, cell),) = ((k, v) for k, v in row.values if v)
        kind = CHANNELS[_NAMES[key]]
        value = Decimal(cell) if kind in {"Continuous", "Counter"} else cell
        yield Decimal(row.timestamp), key, value


class _BoundRanking(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", hide_input_in_errors=True
    )
    case: str
    expert: bool
    prefix_sha256: str
    binding_sha256: str
    response: str


def bound_response(line: bytes, index: int, expert: bool, digest: str) -> bytes:
    """Verify the worker's own mode, case name and input before decoding."""
    reply = _BoundRanking.model_validate_json(line)
    if (
        reply.case != f"case{index:03}.csv"
        or reply.expert != expert
        or reply.prefix_sha256 != digest
        or reply.binding_sha256
        != sha256(bytes.fromhex(digest) + reply.response.encode()).hexdigest()
    ):
        raise ValueError("worker response substitution")
    return reply.response.encode("utf-8")


def decode_ranking(line: bytes) -> tuple[str, ...]:
    """Translate a full worker ranking, rejecting duplicates and unknowns."""
    ranking = _RANK.validate_json(line)
    if len(set(ranking)) != len(ranking) or not _CHANNEL.keys() >= set(ranking):
        raise ValueError("Invalid reference ranking")
    return tuple(_CHANNEL[wire] for wire in ranking)


def read_projection(path: Path) -> bytes:
    """Bound each anonymous input before CSV or JSON decoding."""
    with regular_reader(path) as stream:
        body = stream.read(1_048_577)
    if len(body) > 1_048_576:
        raise ValueError("oversized projected input")
    return body


def decode_graph(body: bytes) -> tuple[tuple[str, str], ...]:
    """Decode anonymous directed edges with the same vocabulary as rankings."""
    with TextIOWrapper(BytesIO(body), encoding="utf-8", newline="") as stream:
        try:
            edges = tuple(
                (_CHANNEL[a], _CHANNEL[b])
                for a, b in csv.reader(stream, strict=True)
            )
        except (KeyError, csv.Error) as error:
            raise ValueError("invalid anonymous graph") from error
    if not edges:
        raise ValueError("empty anonymous graph")
    return edges


def _project(
    source: Path, cases: list[Recording], root: Path, expert: bool
) -> None:
    for i, case in enumerate(cases):
        project_prefix(source, case, root / f"case{i:03}.csv")
    if expert:
        with (
            exclusive_writer(root / "edges.csv") as raw,
            TextIOWrapper(raw, encoding="utf-8", newline="") as stream,
        ):
            writer = csv.writer(stream)
            for edge in expert_edges(source, "full"):
                writer.writerow(
                    (
                        _WIRE[edge.source],
                        _WIRE[edge.target],
                    )
                )


def _predict(
    source: Path, cases: list[Recording], worker: Path, expert: bool
) -> list[tuple[str, ...]]:
    with TemporaryDirectory() as work:
        root = Path(work).resolve()
        (root / "worker.py").write_bytes(worker.read_bytes())
        _project(source, cases, root, expert)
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
        rankings = [decode_ranking(line) for line in result.stdout.splitlines()]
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

    def predict(
        _batch: int, subset: list[Recording], expert: bool
    ) -> list[tuple[str, ...]]:
        return _predict(source, subset, directory / "worker.py", expert)

    _compare(source, directory / "published.csv", counters, mapk, predict)


SYSTEMS = ("coolant", "hydraulics", "probe")
_PARTITIONS = ("train", "validation", "test")
_MODES = ("autonomous", "expert")


def project_batches(source: Path, directory: Path) -> None:
    """Stage only anonymous incident prefixes and each permitted prior."""
    inventory = recordings(source)
    batch = 0
    for mode in _MODES:
        for system in SYSTEMS:
            for partition in _PARTITIONS:
                cases = [
                    row
                    for row in inventory
                    if row.system == system and row.split == partition
                ]
                root = directory / str(batch)
                _project(source, cases, root, mode == "expert")
                batch += 1


def grade_batches(
    source: Path,
    published: Path,
    directory: Path,
    counters: _Counters,
    mapk: _Map,
    *,
    bound: bool = False,
) -> None:
    """Read legacy rankings or require worker bindings for every Linux run."""

    def read_batch(
        batch: int, subset: list[Recording], expert: bool
    ) -> list[tuple[str, ...]]:
        with regular_reader(directory / f"{batch}.out") as stream:
            body = stream.read(1_048_577)
        if len(body) > 1_048_576:
            raise ValueError("Oversized reference output")
        lines = body.splitlines()
        if len(lines) != len(subset):
            raise ValueError("Invalid reference output")
        if not bound:
            return [decode_ranking(line) for line in lines]
        replies: list[tuple[str, ...]] = []
        with TemporaryDirectory() as work:
            for index, (case, line) in enumerate(
                zip(subset, lines, strict=True)
            ):
                path = Path(work) / f"case{index:03}.csv"
                project_prefix(source, case, path)
                digest = sha256(path.read_bytes()).hexdigest()
                raw = bound_response(line, index, expert, digest)
                replies.append(decode_ranking(raw))
        return replies

    _compare(source, published, counters, mapk, read_batch)


def _compare(
    source: Path,
    published: Path,
    counters: _Counters,
    mapk: _Map,
    predict: Callable[[int, list[Recording], bool], list[tuple[str, ...]]],
) -> None:
    batch = 0
    inventory = recordings(source)
    with (
        regular_reader(published) as raw,
        TextIOWrapper(raw, encoding="utf-8") as source_csv,
    ):
        baseline = {row["model"]: row for row in csv.DictReader(source_csv)}
    for mode in _MODES:
        model = (
            "TimeRecency_BaselineUnsupervisedRCA"
            if mode == "autonomous"
            else "CausalPrioTimeRecencyRCA"
        )
        for system in SYSTEMS:
            cases = [item for item in inventory if item.system == system]
            frozen: dict[Recording, tuple[str, ...]] = {}
            for partition in _PARTITIONS:
                subset = [case for case in cases if case.split == partition]
                ranked = predict(batch, subset, mode == "expert")
                batch += 1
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


class _LaggedEdge(BaseModel):
    source: str
    target: str
    lag: int


class _Panel(BaseModel):
    key: str
    channels: tuple[str, ...]
    edges: tuple[_LaggedEdge, ...]


def grade_linux(counters: _Counters, mapk: _Map, graph: _Graph) -> None:
    """Compare independently projected rankings and lag-collapsed panels."""
    from contextlib import redirect_stdout

    source = Path("machine.zip")
    published = Path("upstream/published.csv")
    with (
        exclusive_writer(Path("baseline.jsonl")) as raw,
        TextIOWrapper(raw, encoding="utf-8") as output,
        redirect_stdout(output),
    ):
        grade_batches(
            source, published, Path("batches"), counters, mapk, bound=True
        )
    with regular_reader(Path("discovery.json")) as stream:
        body = stream.read()
    panels = TypeAdapter(tuple[_Panel, ...]).validate_json(body, strict=True)
    if tuple(panel.key for panel in panels) != SYSTEMS:
        raise ValueError("Unexpected industrial discovery panels")
    for system, panel in zip(SYSTEMS, panels, strict=True):
        if system == "hydraulics":
            # The frozen induced graph has no reference positives.
            continue
        result = _Prediction(
            channels=panel.channels,
            edges=tuple((edge.source, edge.target) for edge in panel.edges),
        )
        with (
            exclusive_writer(Path(f"gcastle-{system}.json")) as raw,
            TextIOWrapper(raw, encoding="utf-8") as report,
            redirect_stdout(report),
        ):
            _discovery(source, result, graph)
