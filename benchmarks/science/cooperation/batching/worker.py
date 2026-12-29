"""Isolated public pilot worker. The generator and grading never enter this package's worker."""

import json
import os
import resource
import sys
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from hashlib import sha256
from io import BufferedWriter
from itertools import batched
from pathlib import Path
from time import perf_counter_ns, process_time_ns

from pydantic import TypeAdapter
from science.cooperation.batching.peer import (
    FRAME,
    Arm,
    Delivery,
    Panel,
    Study,
    collect,
)
from science.cooperation.batching.watch import Journal
from science.files import exclusive_writer
from science.registers.provider import Provider, train
from science.registers.triad_reader import Evidence, link, requests

_RECEIPTS = TypeAdapter(dict[str, tuple[Evidence, ...]])


def _single(
    panel: Panel, model: Provider, journal: Journal
) -> tuple[Delivery, ...]:
    results: list[Delivery] = []
    for arm in Arm:
        roster = panel.prepared.rosters[arm.value[:-1]]
        with journal.attempt(arm):
            result = link(requests(roster, model), roster)
        results.append(
            Delivery(panel.source, arm, result.wire, result.evidence)
        )
    return tuple(results)


def _grouped(
    study: Study,
    arm: Arm,
    panels: tuple[Panel, ...],
    model: Provider,
    journal: Journal,
) -> tuple[Delivery, ...]:
    with journal.attempt(arm):
        return collect(study, arm, panels, model)


def _record(
    panel: Panel,
    row: tuple[Delivery, ...],
    wires: BufferedWriter,
    receipts: BufferedWriter,
) -> None:
    digests: dict[str, str] = {}
    evidence: dict[str, tuple[Evidence, ...]] = {}
    for arm, item in zip(Arm, row, strict=True):
        if (
            item.arm != arm
            or item.source != panel.source
            or len(item.evidence) != 24
        ):
            raise ValueError("Reordered transfer")
        wires.write(len(item.wire).to_bytes(4, "big") + item.wire)
        digests[arm.value] = sha256(item.wire).hexdigest()
        evidence[arm.value] = item.evidence
    header = json.dumps([panel.source, digests]).encode()
    receipts.write(
        b"[" + header + b"," + _RECEIPTS.dump_json(evidence) + b"]\n"
    )


def _panels(study: Study, lines: tuple[bytes, ...]) -> tuple[Panel, ...]:
    panels: list[Panel] = []
    for raw in lines:
        projected = FRAME.validate_json(raw, strict=True)
        if FRAME.dump_json(projected) != raw:
            raise ValueError("Invalid projected frame")
        panels.append(Panel.admit(study, projected))
    return tuple(panels)


def _main(mode: str) -> None:
    started = perf_counter_ns()
    initial_cpu = process_time_ns()
    root = Path(os.environ["TEST_TMPDIR"])
    raw = sys.stdin.buffer.read(100 * 65536 + 1)
    if (
        mode not in ("single", "grouped", "concurrent")
        or sha256(raw).hexdigest()
        != "09d2f6a893dc593fb3ed75ffa904af02f6653a3c119d0e047cab9d1d0f1cb184"
    ):
        raise ValueError("Unregistered profile")
    study = Study()
    start = perf_counter_ns()
    model = train()
    training = perf_counter_ns() - start
    with exclusive_writer(root / "model.json") as output:
        output.write(model.artifact)
    timings: list[dict[str, int]] = []
    with (
        exclusive_writer(root / "wires.bin") as archive,
        exclusive_writer(root / "receipts.jsonl") as entries,
        exclusive_writer(root / "groups.jsonl") as stream,
        ThreadPoolExecutor(max_workers=4) as pool,
    ):
        journal = Journal(stream)
        for index, lines in enumerate(
            batched(raw.splitlines(), 10, strict=True)
        ):
            with journal.group(index):
                tick = perf_counter_ns()
                panels = _panels(study, lines)
                ready = perf_counter_ns()
                if mode == "single":
                    rows = tuple(
                        _single(panel, model, journal) for panel in panels
                    )
                else:
                    if mode == "concurrent":
                        futures = [
                            pool.submit(
                                _grouped, study, arm, panels, model, journal
                            )
                            for arm in Arm
                        ]
                        _, pending = wait(futures, return_when=FIRST_EXCEPTION)
                        for queued in pending:
                            queued.cancel()
                        wait(futures)
                        columns = tuple(task.result() for task in futures)
                    else:
                        columns = tuple(
                            _grouped(study, arm, panels, model, journal)
                            for arm in Arm
                        )
                    rows = tuple(zip(*columns, strict=True))
                solved = perf_counter_ns()
                for panel, row in zip(panels, rows, strict=True):
                    _record(panel, row, archive, entries)
                timings.append(
                    {
                        "context_ns": ready - tick,
                        "solve_ns": solved - ready,
                        "archive_ns": perf_counter_ns() - solved,
                    }
                )
    children = resource.getrusage(resource.RUSAGE_CHILDREN)
    counts = {
        "elapsed_ns": perf_counter_ns() - started,
        "training_ns": training,
        "worker_cpu_ns": process_time_ns() - initial_cpu,
        "child_cpu_ns": round((children.ru_utime + children.ru_stime) * 1e9),
        "largest_child_rss_kib": children.ru_maxrss,
        "worker_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "groups": timings,
    }
    with exclusive_writer(root / "costs.json") as stream:
        stream.write(json.dumps(counts, allow_nan=False).encode())


if __name__ == "__main__":
    _main(sys.argv[1])
