"""Compare retained scalar histories across threads and spawned processes."""

import json
import resource
from concurrent.futures import Executor, ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass, field
from multiprocessing import get_context
from time import perf_counter_ns, process_time_ns

from eskg.capacity.resources import percentiles, sample
from science.evidence import create, publish
from science.investigation_cost.measure import Batch, measure_batch
from science.investigation_cost.revision import compare, history


def _children_ns() -> int:
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return round((usage.ru_utime + usage.ru_stime) * 1e9)


@dataclass(slots=True)
class _Schedule:
    pool: Executor
    wall: list[int] = field(default_factory=list)
    client_ns: int = 0
    setup_ns: int = 0
    children_ns: int = 0
    peaks: dict[str, int] = field(default_factory=dict)

    def record(self, batch: Batch) -> None:
        self.wall.append(batch.wall_ns)
        self.client_ns += batch.cpu_ns
        for request in batch.requests:
            self.peaks[request.worker] = max(
                self.peaks.get(request.worker, 0), request.worker_peak_kib
            )

    def close(self) -> None:
        before = _children_ns()
        start = perf_counter_ns()
        cpu = process_time_ns()
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.client_ns += process_time_ns() - cpu
        self.setup_ns += perf_counter_ns() - start
        self.children_ns = _children_ns() - before

    def summary(self) -> dict[str, object]:
        cold, *warm = self.wall
        return {
            "first_batch_ns": cold,
            "setup_shutdown_ns": self.setup_ns,
            "warm_batch_ns": percentiles(warm),
            "all_chains_per_s": len(self.wall)
            * 4e9
            / (sum(self.wall) + self.setup_ns),
            "warm_chains_per_s": len(warm) * 4e9 / sum(warm),
            "client_cpu_ns": self.client_ns,
            "joined_child_cpu_ns": self.children_ns,
            "worker_peak_kib": self.peaks,
            "batches_ns": self.wall,
        }


def _open(parallel: bool) -> _Schedule:
    start = perf_counter_ns()
    cpu = process_time_ns()
    pool = (
        ProcessPoolExecutor(max_workers=4, mp_context=get_context("spawn"))
        if parallel
        else ThreadPoolExecutor(max_workers=1)
    )
    return _Schedule(
        pool,
        client_ns=process_time_ns() - cpu,
        setup_ns=perf_counter_ns() - start,
    )


def _main() -> None:
    publish("worker.json", json.dumps(sample(), sort_keys=True).encode())
    modes = ("serial", "spawn")
    schedules: dict[str, _Schedule] = {}
    try:
        for mode in modes:
            schedules[mode] = _open(mode == "spawn")
        with create("deliveries.jsonl") as stream:
            for index in range(26):
                seeds = range(200 + 4 * index, 204 + 4 * index)
                inputs = tuple(history(seed) for seed in seeds)
                pair: dict[str, Batch] = {}
                for mode in modes if index % 2 == 0 else modes[::-1]:
                    schedule = schedules[mode]
                    batch = measure_batch(schedule.pool, inputs, True)
                    schedule.record(batch)
                    pair[mode] = batch
                    evidence = {
                        "mode": mode,
                        "batch": index,
                        "wall_ns": batch.wall_ns,
                        "requests": [
                            row.evidence(seed)
                            for row, seed in zip(
                                batch.requests, seeds, strict=True
                            )
                        ],
                    }
                    stream.write(
                        json.dumps(evidence, sort_keys=True).encode() + b"\n"
                    )
                    stream.flush()
                for left, right in zip(
                    pair["serial"].requests, pair["spawn"].requests, strict=True
                ):
                    compare(left.chain.documents, right.chain.documents)
    finally:
        for schedule in reversed(schedules.values()):
            schedule.close()
    report: dict[str, object] = {
        name: schedule.summary() for name, schedule in schedules.items()
    }
    report["parent_peak_kib"] = resource.getrusage(
        resource.RUSAGE_SELF
    ).ru_maxrss
    publish(
        "parallel.json",
        json.dumps(report, sort_keys=True, allow_nan=False).encode(),
    )


if __name__ == "__main__":
    _main()
