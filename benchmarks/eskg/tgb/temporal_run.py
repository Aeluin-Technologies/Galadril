"""Full TGB reference replay with temporal queries and controlled maintenance."""

import json
import os
import resource
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic_ns, process_time_ns
from zipfile import ZipFile

import numpy as np
from eskg.download import fetch
from eskg.tgb.journal import verify
from eskg.tgb.replay import GITHUB, POLECAT, Summary, capture, compare
from eskg.tgb.run import PINS
from eskg.tgb.source import Dataset, header, inspect_archive
from eskg.tgb.temporal import (
    CUTS,
    Event,
    Index,
    Probe,
    Records,
    apply,
    changes,
    connect,
    retrieve,
    words,
)

SOURCES = 1024
AFFECTED = 256
SPLITS = {
    Dataset.POLECAT: (1_246_556, 266_736, 266_318),
    Dataset.GITHUB: (12_249_711, 2_624_934, 2_624_932),
}


def sample(index: Index) -> list[int]:
    """Freeze real mixed-relation keys plus a broad systematic sample and a hub."""
    roots, starts, counts = np.unique(
        index.heads, return_index=True, return_counts=True
    )
    labels = np.take(index.records[:, 4], index.offsets)
    mixed = np.compress(
        np.not_equal(
            np.minimum.reduceat(labels, starts),
            np.maximum.reduceat(labels, starts),
        ),
        roots,
    )
    if len(mixed) < AFFECTED or len(roots) < 2 * SOURCES:
        raise ValueError("Insufficient mixed relation population")
    selected: dict[int, None] = dict.fromkeys(
        words(
            np.take(
                mixed, np.linspace(0, len(mixed) - 1, AFFECTED, dtype=np.int64)
            )
        )
    )
    hub = int(np.argmax(counts))
    selected[words(roots[hub : hub + 1])[0]] = None
    remaining = np.delete(
        roots,
        np.searchsorted(roots, np.asarray(list(selected), dtype=np.uint64)),
    )
    positions = np.linspace(
        0, len(remaining) - 1, SOURCES - len(selected), dtype=np.int64
    )
    for key in words(np.take(remaining, positions)):
        selected[key] = None
    if (
        len(selected) != SOURCES
        or sum(len(index.postings(k)) for k in selected) > 1_000_000
    ):
        raise ValueError("Query verification budget exceeded")
    return list(selected)


def replay(
    archive: ZipFile, name: str, keys: list[int], index: Index, summary: Summary
) -> dict[int, list[Event]]:
    """Independently scan raw CSV, validating full split bags and selected occurrences."""
    base: dict[int, list[Event]] = {key: [] for key in keys}
    relations: Counter[int] = Counter()
    first, middle, last = summary.splits
    with archive.open(name) as stream:
        stream.readline(257)
        for i, raw in enumerate(stream, 1):
            instant, src, dst, kind = map(int, raw.split(b","))
            relations[kind] += 1
            if src in base:
                base[src].append((instant, i, src, dst, kind))
            if i in (first, first + middle, first + middle + last):
                values, counts = np.unique(
                    index.records[:i, 4], return_counts=True
                )
                if (
                    dict(zip(words(values), words(counts), strict=True))
                    != relations
                ):
                    raise ValueError("Incorrect complete split relation counts")
    for key, events in base.items():
        offsets = index.postings(key)
        if not events or not np.array_equal(
            index.records[offsets], np.asarray(events, dtype=np.uint64)
        ):
            raise ValueError("Outgoing role index disagrees with source replay")
    return base


def reference(
    events: list[Event], count: int, rank: int, known: int
) -> list[Event]:
    """Apply the independent edit script to the source bag in chronological order."""
    if rank >= AFFECTED or known < 8:
        return events
    instant, ordinal, source, target, kind = events[0]
    visible = events.copy()
    visible.append((instant, count + rank + 1, source, target, kind))
    if 12 <= known < 16:
        visible.pop(0)
    if known >= 20:
        visible[0] = (instant - 1, ordinal, source, target, kind)
    return sorted(visible)


def probes(
    events: list[Event], bounds: tuple[int, int, int]
) -> dict[str, Probe]:
    """Use split endpoints, original valid instant, adjacent instant and relation union."""
    instant, _, key, _, _ = events[0]
    kinds = sorted({row[4] for row in events})
    return {
        "train": Probe(key, -1, bounds[0], ()),
        "validation": Probe(key, -1, bounds[1], ()),
        "complete": Probe(key, -1, bounds[2], ()),
        "point": Probe(key, instant, instant, ()),
        "prior_point": Probe(key, instant - 1, instant - 1, ()),
        "relations": Probe(
            key, -1, bounds[2], (kinds[0], kinds[-1] if len(kinds) > 1 else -1)
        ),
    }


def query(
    index: Index,
    folder: Path,
    base: dict[int, list[Event]],
    summary: Summary,
    known: int,
    phase: str,
) -> None:
    """Time complete materialization and compare every occurrence outside the timer."""
    bounds = (*summary.thresholds, words(index.records[-1:, 0])[0])
    times: dict[str, list[int]] = {}
    counts: Counter[str] = Counter()
    hits: Counter[str] = Counter()
    mixed = 0
    started = process_time_ns()
    with connect(folder) as db:
        for rank, events in enumerate(base.values()):
            rows = reference(events, len(index.records), rank, known)
            for name, probe in probes(events, bounds).items():
                before = monotonic_ns()
                actual = retrieve(index, db, probe, known)
                elapsed = monotonic_ns() - before
                wanted = [
                    row
                    for row in rows
                    if probe.low <= row[0] <= probe.high
                    and (not probe.relations or row[4] in probe.relations)
                ]
                if actual != wanted:
                    raise ValueError(
                        f"{name} mismatch at probe {rank} and cut {known}"
                    )
                times.setdefault(name, []).append(elapsed)
                counts[name] += len(actual)
                hits[name] += bool(actual)
                if name == "relations" and len({row[4] for row in actual}) >= 2:
                    mixed += 1
    if (
        not mixed
        or len(times) != 6
        or any(len(values) != SOURCES for values in times.values())
    ):
        raise ValueError("Missing temporal coverage")
    metrics = {}
    for name, values in times.items():
        ordered = sorted(values)
        metrics[name] = {
            "n": len(values),
            "rows": counts[name],
            "hits": hits[name],
            **{
                f"p{p}_ns": ordered[(p * len(values) + 99) // 100 - 1]
                for p in (50, 95, 99)
            },
        }
    print(
        json.dumps(
            {
                "phase": phase,
                "synthetic_known": known,
                "metrics": metrics,
                "mixed_hits": mixed,
                "verification_inclusive_cpu_ns": process_time_ns() - started,
            }
        ),
        flush=True,
    )
    path = (
        Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"])
        / f"{phase}-{known}.json"
    )
    path.write_text(json.dumps(times))


def _records(path: Path, count: int) -> Records:
    if path.stat().st_size != 40 * count:
        raise ValueError("Unexpected spool length")
    return np.memmap(path, mode="r", dtype=">u8", shape=(count, 5))


def run(dataset: Dataset, folder: Path) -> None:
    """Load, verify, mutate and reopen one complete pinned dataset."""
    layout = GITHUB if dataset == Dataset.GITHUB else POLECAT
    size, digest = PINS[dataset]
    path = folder / "source.zip"
    spool = folder / "events"
    fetch(dataset.url, path, size=size, max_bytes=size, sha256=digest)
    start, cpu = monotonic_ns(), process_time_ns()
    with ZipFile(path) as archive:
        members = inspect_archive(archive, dataset)
        clock = "timestamp" if dataset == Dataset.GITHUB else "date"
        if header(
            archive, members.edges
        ) != f"{clock},head,tail,relation_type" or (
            members.types and header(archive, members.types) != "node_id,type"
        ):
            raise ValueError("Unexpected source schema")
        summary = capture(archive, members, layout, spool)
        if summary.splits != SPLITS[dataset]:
            raise ValueError("Unexpected chronological split")
        index = Index.build(_records(spool, layout.events), folder)
        ingest = monotonic_ns() - start
        ingest_cpu = process_time_ns() - cpu
        boundaries = compare(archive, members, summary, spool)
        keys = sample(index)
        base = replay(archive, members.edges, keys, index, summary)
    path.unlink()
    print(
        json.dumps(
            {
                "dataset": dataset,
                "sha256": digest,
                "events": layout.events,
                "distinct_timestamps": boundaries,
                "observed_splits": summary.splits,
                "thresholds": summary.thresholds,
                "relations": len(summary.relations),
                "ingest_ns": ingest,
                "ingest_cpu_ns": ingest_cpu,
                "spool_bytes": spool.stat().st_size,
            }
        ),
        flush=True,
    )
    edits = changes(
        index.records, [base[key][0][1] - 1 for key in keys[:AFFECTED]]
    )
    query(index, folder, base, summary, 5, "initial")
    for step in edits:
        with connect(folder) as db:
            before, used = monotonic_ns(), process_time_ns()
            apply(db, step)
            wall_ns = monotonic_ns() - before
            cpu_ns = process_time_ns() - used
        print(
            json.dumps(
                {
                    "known": step[0].known,
                    "edits": len(step),
                    "commit_ns": wall_ns,
                    "commit_cpu_ns": cpu_ns,
                }
            ),
            flush=True,
        )
        query(index, folder, base, summary, step[0].known, "initial")
    del index
    index = Index.open(_records(spool, layout.events), folder)
    for cut in CUTS:
        query(index, folder, base, summary, cut, "reopened")
    print(
        json.dumps(
            {
                "verified_queries": 2 * len(CUTS) * 6 * SOURCES,
                "wall_ns": monotonic_ns() - start,
                "cpu_ns": process_time_ns() - cpu,
                "peak_rss_kib": resource.getrusage(
                    resource.RUSAGE_SELF
                ).ru_maxrss,
                "retained_projection_bytes": sum(
                    file.stat().st_size for file in folder.iterdir()
                ),
            }
        ),
        flush=True,
    )

    verify(Path(sys.argv[2]).absolute(), spool, layout.events, base, AFFECTED)


if __name__ == "__main__":
    with TemporaryDirectory(dir=os.environ["TEST_TMPDIR"]) as scratch:
        run(Dataset(sys.argv[1]), Path(scratch))
