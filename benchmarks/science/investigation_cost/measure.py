"""Bounded paired load on actual scalar studies in a single BuildBuddy worker."""

import json
import resource
import sys
from concurrent.futures import Executor, ThreadPoolExecutor
from dataclasses import dataclass, field
from hashlib import sha256
from importlib.metadata import version
from multiprocessing import current_process
from time import perf_counter_ns, process_time_ns

from eskg.capacity.resources import percentiles, sample
from science.evidence import create, publish
from science.investigation_cost.revision import (
    Chain,
    History,
    compare,
    history,
    run,
)


@dataclass(frozen=True, slots=True)
class _Request:
    chain: Chain
    queue_ns: int
    worker: str
    worker_peak_kib: int
    wall_ns: int

    def evidence(self, seed: int) -> dict[str, object]:
        documents = [document.encode() for document in self.chain.documents]
        return {
            "seed": seed,
            "worker": self.worker,
            "worker_peak_kib": self.worker_peak_kib,
            "wall_ns": self.wall_ns,
            "queue_ns": self.queue_ns,
            "elapsed_ns": self.chain.elapsed_ns,
            "replay_ns": self.chain.replay_ns,
            "study_calls": self.chain.study_calls,
            "report_bytes": [len(raw) for raw in documents],
            "report_sha256": [sha256(raw).hexdigest() for raw in documents],
        }


def _measure(windows: History, retain: bool, submitted: int) -> _Request:
    started = perf_counter_ns()
    chain = run(windows, retain=retain)
    return _Request(
        chain,
        started - submitted,
        current_process().name,
        resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        perf_counter_ns() - submitted,
    )


@dataclass(frozen=True, slots=True)
class Batch:
    """At most four completed requests and client process counters."""

    requests: tuple[_Request, ...]
    wall_ns: int
    cpu_ns: int
    peak_rss_kib: int


def measure_batch(
    pool: Executor, inputs: tuple[History, ...], retain: bool
) -> Batch:
    """Measure until all results have returned and bound queue admission."""
    if not 1 <= len(inputs) <= 4:
        raise ValueError("Expected one to four chains")

    started = perf_counter_ns()
    cpu = process_time_ns()
    futures = [
        pool.submit(_measure, windows, retain, perf_counter_ns())
        for windows in inputs
    ]
    completed = tuple(task.result() for task in futures)
    return Batch(
        completed,
        perf_counter_ns() - started,
        process_time_ns() - cpu,
        resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    )


def _json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, allow_nan=False).encode()


@dataclass(slots=True)
class _Series:
    """Keep scalar measurements, releasing documents after each paired batch."""

    duration_ns: int = 0
    cpu_ns: int = 0
    calls: int = 0
    wall: list[int] = field(default_factory=list)
    queue: list[int] = field(default_factory=list)
    elapsed: list[tuple[int, ...]] = field(default_factory=list)
    replay: list[tuple[int, ...]] = field(default_factory=list)

    def add(self, batch: Batch) -> None:
        self.duration_ns += batch.wall_ns
        self.cpu_ns += batch.cpu_ns
        for request in batch.requests:
            self.wall.append(request.wall_ns)
            self.queue.append(request.queue_ns)
            self.elapsed.append(request.chain.elapsed_ns)
            self.replay.append(request.chain.replay_ns)
            self.calls += request.chain.study_calls

    def summary(self) -> dict[str, object]:
        return {
            "chains": len(self.wall),
            "study_calls": self.calls,
            "chains_per_second": len(self.wall) * 1e9 / self.duration_ns,
            "cpu_ns_per_chain": self.cpu_ns / len(self.wall),
            "wall_ns": percentiles(self.wall),
            "queue_ns": percentiles(self.queue),
            "service_ns": percentiles(
                [w - q for w, q in zip(self.wall, self.queue, strict=True)]
            ),
            "elapsed_by_depth_ns": [
                percentiles(list(row))
                for row in zip(*self.elapsed, strict=True)
            ],
            "replay_by_depth_ns": [
                percentiles(list(row)) for row in zip(*self.replay, strict=True)
            ],
        }


def _profile(workers: int) -> dict[str, object]:
    modes = ("rebuild", "retain")
    collected = {mode: _Series() for mode in modes}
    with (
        ThreadPoolExecutor(max_workers=workers) as pool,
        create(f"chains-{workers}.jsonl") as stream,
    ):
        for index in range(25):
            seeds = range(4 * index, 4 * (index + 1))
            inputs = tuple(history(seed) for seed in seeds)
            pair: dict[str, Batch] = {}
            for mode in modes if index % 2 == 0 else modes[::-1]:
                try:
                    batch = measure_batch(pool, inputs, mode == "retain")
                except Exception as error:
                    stream.write(
                        _json(
                            {
                                "batch": index,
                                "mode": mode,
                                "failure": type(error).__name__,
                            }
                        )
                        + b"\n"
                    )
                    raise
                pair[mode] = batch
                collected[mode].add(batch)
                stream.write(
                    _json(
                        {
                            "mode": mode,
                            "batch": index,
                            "wall_ns": batch.wall_ns,
                            "cpu_ns": batch.cpu_ns,
                            "process_peak_rss_kib": batch.peak_rss_kib,
                            "requests": [
                                request.evidence(seed)
                                for request, seed in zip(
                                    batch.requests, seeds, strict=True
                                )
                            ],
                        }
                    )
                    + b"\n"
                )
                stream.flush()
            for left, right in zip(
                pair["rebuild"].requests,
                pair["retain"].requests,
                strict=True,
            ):
                compare(left.chain.documents, right.chain.documents)
    return {mode: series.summary() for mode, series in collected.items()}


def _main() -> None:
    worker = sample()
    publish("worker.json", _json(worker))
    initial = history(100)
    first = _measure(initial, True, perf_counter_ns())
    publish("first-use.json", _json(first.evidence(100)))
    summary: dict[str, object] = {
        "python": sys.version,
        "first_use_ns": first.wall_ns,
        "worker": {
            field: worker[field]
            for field in (
                "affinity_cpus",
                "cpu_model",
                "vm_memory",
                "visible_cgroup",
                "visible_cgroup_v1",
            )
        },
        "versions": {
            name: version(name)
            for name in ("dowhy", "numpy", "pandas", "pydantic", "networkx")
        },
    }
    for workers in (1, 4):
        summary[str(workers)] = _profile(workers)
    summary["process_peak_rss_kib"] = resource.getrusage(
        resource.RUSAGE_SELF
    ).ru_maxrss
    publish("summary.json", _json(summary))
    print(_json(summary).decode())


if __name__ == "__main__":
    _main()
