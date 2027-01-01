"""Private custodian for the fixed training scenarios and prefix verification."""

import sys
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from science.causal_memory.delivery import read_flat, read_journal
from science.causrca import Recording, recordings
from science.causrca_eval import expert_edges, truth
from science.causrca_eval.advice_graph import promote
from science.causrca_eval.runner import (
    SYSTEMS,
    bound_response,
    decode_graph,
    decode_ranking,
    project_prefix,
)
from science.causrca_eval.triage_plan import (
    PARTITIONS,
    Fit,
    Prefix,
    autonomous,
    read,
)
from science.causrca_eval.triage_score import Ranking, estimate, merit


@dataclass(frozen=True)
class Case:
    """Bound counterfactual rankings before opening manipulated variables."""

    key: Recording
    current: Prefix
    graph: Ranking
    official: Ranking


def _roster(source: Path, batch: int) -> tuple[Recording, ...]:
    system, split = divmod(batch, 3)
    return tuple(
        c
        for c in recordings(source)
        if c.system == SYSTEMS[system] and c.split == PARTITIONS[split]
    )


def _timed(
    reader: Callable[[bytes], bytes], times: list[int]
) -> Callable[[bytes], bytes]:
    def measure(data: bytes) -> bytes:
        start = perf_counter_ns()
        value = reader(data)
        times.append(perf_counter_ns() - start)
        return value

    return measure


def inputs(
    root: Path, batch: int, costs: dict[str, list[int]] | None = None
) -> tuple[Case, ...]:
    """Regenerate each prefix and check expert graph, order and worker bindings.

    Training needs only the independent flat implementation. In evaluation
    any carrier mismatch or permission loss invalidates the entire result.
    """
    source = (root / "machine.zip").resolve(strict=True)
    directory = root / "batches"
    current = autonomous(directory, batch)
    graph = decode_graph(read(directory / str(batch + 9) / "edges.csv"))
    if graph != tuple(
        (e.source, e.target) for e in expert_edges(source, "full")
    ):
        raise ValueError("Expert graph mismatch")
    expert = read(directory / f"{batch + 9}.out").splitlines()
    result: list[Case] = []
    with TemporaryDirectory() as work:
        for i, (case, item, response) in enumerate(
            zip(_roster(source, batch), current, expert, strict=True)
        ):
            file = Path(work) / f"case{i:03}.csv"
            project_prefix(source, case, file)
            if sha256(read(file)).hexdigest() != item.digest:
                raise ValueError("Unexpected prefix")
            other = decode_ranking(
                bound_response(response, i, True, item.digest)
            )
            flat = (
                read_flat if costs is None else _timed(read_flat, costs["flat"])
            )
            advice = promote(item.ranking, item.alarms, graph, flat)
            if costs is not None:
                journal = promote(
                    item.ranking,
                    item.alarms,
                    graph,
                    _timed(read_journal, costs["journal"]),
                )
                if advice != journal:
                    raise ValueError("Different graph transfers")
            result.append(Case(case, item, advice, other))
    return tuple(result)


def training(root: Path) -> bytes:
    """Learn only four scenario-weighted estimates from the training runs."""
    source = (root / "machine.zip").resolve(strict=True)
    rows = tuple(row for i in (0, 3, 6) for row in inputs(root, i))
    if len(rows) != 72 or any(row.key.split != "train" for row in rows):
        raise ValueError("Expected complete training partition")
    samples: dict[tuple[str, int], list[tuple[str, Fraction]]] = {}
    for row in rows:
        actual = truth(source, row.key.selection)
        group = f"{row.key.system}/{row.key.scenario}"
        initial = merit(actual, row.current.ranking)
        for provider, ranking in (("G", row.graph), ("P", row.official)):
            change = merit(actual, ranking) - initial
            samples.setdefault((provider, row.current.stratum), []).append(
                (group, change)
            )
    model = Fit(
        graph=(
            estimate(tuple(samples.get(("G", 1), ()))),
            estimate(tuple(samples.get(("G", 2), ()))),
        ),
        official=(
            estimate(tuple(samples.get(("P", 1), ()))),
            estimate(tuple(samples.get(("P", 2), ()))),
        ),
    )
    return model.model_dump_json().encode("ascii")


if __name__ == "__main__":
    sys.stdout.buffer.write(training(Path(sys.argv[1])))
