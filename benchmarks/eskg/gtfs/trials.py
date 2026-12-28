"""Balanced repeated GTFS segment comparisons starting from a common frozen base."""

import json
import resource
from hashlib import sha256
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns, process_time_ns

from eskg.gtfs.maintenance import Snapshot, compare, snapshot
from eskg.gtfs.materialize import Rule
from eskg.gtfs.scenarios import (
    RATES,
    Change,
    Feed,
    Fixture,
    Operation,
    apply_delivery,
    delivery,
    edits,
    verify_delivery,
)
from eskg.gtfs.seed import Tables, fixture
from eskg.gtfs.successor import expand_state


def order(scale: int, feed: Feed, op: Operation, rate: int) -> tuple[bool, ...]:
    """Shuffle five candidate-first and five full-first pairs by stable priority."""
    cell = tuple(Feed).index(feed) * len(Operation) + tuple(Operation).index(op)
    case = cell * len(RATES) + RATES.index(rate)

    def priority(index: int) -> tuple[bytes, int]:
        fields = (
            "eskg-study-v1",
            f"gtfs-segments-v2-{scale}",
            str(case),
            str(index),
            "0",
        )
        parts = (field.encode() for field in fields)
        encoded = b"".join(len(p).to_bytes(8, "big") + p for p in parts)
        return sha256(encoded).digest(), index

    return tuple(i < 5 for i in sorted(range(10), key=priority))


def treatment(base: Fixture, op: Operation, rate: int) -> Change:
    """Apply a separately labelled one-key floor only to rounded-away edits."""
    change = edits(base, op, rate, minimum_one=True)
    population = base.calendar if op == Operation.MODIFY else base.routes
    if rate and population and (not change.selected or not change.events):
        raise ValueError("Nonzero treatment has no changed key")
    if not rate and (change.selected or change.events):
        raise ValueError("Zero-rate treatment is not the unchanged checkpoint")
    return change


def _writes() -> dict[str, int]:
    """Read Linux per-process counters, allowing unavailable measurements."""
    try:
        lines = Path("/proc/self/io").read_text().splitlines()
    except OSError:
        return {}
    return {
        key: int(count)
        for line in lines
        if (key := line.partition(":")[0]) in ("syscw", "write_bytes")
        and (count := line.partition(":")[2].strip()).isdecimal()
    }


def measure(
    root: Path,
    maps: tuple[Rule, ...],
    tables: Tables,
    base: Fixture,
    change: Change,
    feed: Feed,
    first: Snapshot | None,
) -> tuple[Snapshot, dict[str, int]]:
    """Charge the same feed reconciliation and expansion to both segment paths."""
    data = delivery(change, feed)
    counters = _writes()
    blocks = resource.getrusage(resource.RUSAGE_SELF).ru_oublock
    start = perf_counter_ns()
    cpu = process_time_ns()
    observed = apply_delivery(base, data)
    admission = perf_counter_ns() - start
    successor = expand_state(tables, observed.final)
    # Avoid identity shortcuts for shared unchanged row dictionaries.
    for name in ("SHAPES", "STOPS", "AGENCY", "FEED_INFO"):
        successor[name] = [row.copy() for row in successor[name]]
    prepared = perf_counter_ns() - start
    prior = (tables, first) if first is not None else None
    result = snapshot(root, maps, successor, prior=prior)
    elapsed_cpu = process_time_ns() - cpu
    elapsed = perf_counter_ns() - start
    metrics = {
        "wall_ns": elapsed,
        "cpu_ns": elapsed_cpu,
        "output_blocks": resource.getrusage(resource.RUSAGE_SELF).ru_oublock
        - blocks,
        "admission_ns": admission,
        "expansion_ns": prepared - admission,
        "segments_ns": result.wall_ns,
        "segments_cpu_ns": result.cpu_ns,
        "detection_ns": result.detection_ns,
        "logical_bytes": result.logical_bytes,
        "segments": result.writes,
    }
    for key, value in _writes().items():
        if key in counters and value >= counters[key]:
            metrics[key] = value - counters[key]
    verify_delivery(base, change, feed, observed)
    return result, metrics


def _summary(
    samples: list[tuple[dict[str, int], dict[str, int]]],
) -> dict[str, object]:
    result: dict[str, object] = {}
    for key in (
        "wall_ns",
        "cpu_ns",
        "write_bytes",
        "syscw",
        "logical_bytes",
        "segments_ns",
    ):
        if not all(key in a and key in b for a, b in samples):
            result[key] = None
            continue
        differences = [a[key] - b[key] for a, b in samples]
        ratios = [a[key] / b[key] for a, b in samples if b[key]]
        result[key] = {
            "difference": [
                min(differences),
                median(differences),
                max(differences),
            ],
            "ratio": [min(ratios), median(ratios), max(ratios)]
            if len(ratios) == len(samples)
            else None,
        }
    return result


def trials(
    root: Path,
    maps: tuple[Rule, ...],
    tables: Tables,
    scale: int,
    feed: Feed,
    op: Operation,
) -> None:
    """Run seven separate rate cells and retain every raw pair before aggregation."""
    base = fixture(tables)
    first = snapshot(root / "before", maps, tables)
    population = len(base.calendar if op == Operation.MODIFY else base.routes)
    for rate in RATES:
        change = treatment(base, op, rate)
        schedule = order(scale, feed, op, rate)
        nominal = edits(base, op, rate).selected
        metadata = {
            "protocol": "gtfs-segments-v2",
            "replay_check": "separate-two-cut",
            "scale": scale,
            "feed": feed,
            "operation": op,
            "rate": rate,
            "population": population,
            "selected": change.selected,
            "realized_rate": 100 * change.selected / population
            if population
            else None,
            "supplement": nominal != change.selected,
            "frozen_selected": nominal,
            "degenerate": change.degenerate,
            "events": len(change.events),
        }
        print(
            json.dumps(
                {**metadata, "stage": "schedule", "candidate_first": schedule}
            ),
            flush=True,
        )
        samples: list[tuple[dict[str, int], dict[str, int]]] = []
        for index, candidate_first in enumerate(schedule):
            with TemporaryDirectory(dir=root) as work:
                results: dict[bool, tuple[Snapshot, dict[str, int]]] = {}
                for candidate in (candidate_first, not candidate_first):
                    out = Path(work) / ("candidate" if candidate else "full")
                    results[candidate] = measure(
                        out,
                        maps,
                        tables,
                        base,
                        change,
                        feed,
                        first if candidate else None,
                    )
                inc, a = results[True]
                full, b = results[False]
                compare(inc, full)
                samples.append((a, b))
                print(
                    json.dumps(
                        {
                            **metadata,
                            "stage": "segment_pair",
                            "repetition": index,
                            "candidate_first": candidate_first,
                            "candidate": a,
                            "full": b,
                        }
                    ),
                    flush=True,
                )
        print(
            json.dumps(
                {
                    **metadata,
                    "stage": "segment_summary",
                    "metrics": _summary(samples),
                }
            ),
            flush=True,
        )
