"""Paired immutable segment maintenance and full rebuild accounting."""

import os
import resource
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter_ns, process_time_ns

from eskg.gtfs.control import render_rule
from eskg.gtfs.materialize import Data, Rule
from eskg.gtfs.partition import ShapeFiles, render_shapes


@dataclass(frozen=True, slots=True)
class Snapshot:
    """An ordered in-process manifest over immutable fsynced rule files."""

    files: tuple[Path, ...]
    writes: int
    logical_bytes: int
    output_blocks: int
    cpu_ns: int
    wall_ns: int
    detection_ns: int


def snapshot(
    root: Path,
    maps: tuple[Rule, ...],
    after: Data,
    *,
    prior: tuple[Data, Snapshot] | None = None,
    parts: ShapeFiles | None = None,
) -> Snapshot:
    """Retain the base and publish a new in-process manifest only after fsync."""
    start = perf_counter_ns()
    cpu = process_time_ns()
    blocks = resource.getrusage(resource.RUSAGE_SELF).ru_oublock
    root.mkdir()
    files: list[Path] = []
    writes = 0
    size = 0
    dirty = set(after)
    detection = 0
    if prior:
        base, before = prior
        if base.keys() != after.keys() or len(before.files) != len(maps):
            raise ValueError("Different mapping or table universe")
        started = perf_counter_ns()
        dirty = {k for k in after if base[k] != after[k]}
        detection = perf_counter_ns() - started
    parents = {rule.map_id or rule.table: rule for rule in maps}
    for index, rule in enumerate(maps):
        parent = parents[rule.target] if rule.target else None
        if (
            prior
            and rule.table not in dirty
            and (not parent or parent.table not in dirty)
        ):
            files.append(prior[1].files[index])
            continue
        path = root / f"{index:03}.nt"
        with path.open("xb") as output:
            if parts is not None and rule.table == "SHAPES":
                render_shapes(after, maps, rule, parts, output)
            else:
                render_rule(after, maps, rule, output)
            output.flush()
            os.fsync(output.fileno())
            size += output.tell()
        files.append(path)
        writes += 1
    directory = os.open(root, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return Snapshot(
        tuple(files),
        writes,
        size,
        resource.getrusage(resource.RUSAGE_SELF).ru_oublock - blocks,
        process_time_ns() - cpu,
        perf_counter_ns() - start,
        detection,
    )


def compare(candidate: Snapshot, full: Snapshot) -> None:
    """Read every retained and new segment, including zero-length outputs."""
    for left, right in zip(candidate.files, full.files, strict=True):
        with left.open("rb") as a, right.open("rb") as b:
            while True:
                block = a.read(1 << 20)
                if block != b.read(1 << 20):
                    raise ValueError(
                        "Incremental RDF segment differs from full"
                    )
                if not block:
                    break
