"""Bound the large shape-point self join without changing rule commitments."""

import csv
import re
from contextlib import ExitStack
from hashlib import sha256
from heapq import merge
from pathlib import Path
from typing import BinaryIO, Self, TextIO

from eskg.gtfs.control import Commitment, checked_rule, render_rule
from eskg.gtfs.materialize import Data, Rule
from eskg.gtfs.seed import Record, Tables, required


class ShapeFiles:
    """Keep every parent and child of one shape_id in the same bounded bucket."""

    def __init__(self, root: Path, count: int = 128) -> None:
        if not 1 <= count <= 128:
            raise ValueError("Invalid partition count")
        self.paths = [root / f"shapes-{i}.csv" for i in range(count)]
        self.stack = ExitStack()
        self.files: list[TextIO] = []
        self.headers: tuple[str, ...] = ()
        self.sizes = [0] * count
        self.ids: set[str] = set()

    def __enter__(self) -> Self:
        with ExitStack() as stack:
            self.files = [
                stack.enter_context(
                    path.open("x", encoding="utf-8", newline="")
                )
                for path in self.paths
            ]
            self.stack = stack.pop_all()
        return self

    def __exit__(self, *_: object) -> None:
        self.stack.close()

    def add(self, row: Record) -> None:
        """Save all fields, preserving the original CSV absent-field convention."""
        key = required(row, "shape_id")
        if not self.headers:
            self.headers = tuple(row)
        if tuple(row) != self.headers:
            raise ValueError("Unexpected shape schema")
        bucket = int.from_bytes(sha256(key.encode()).digest()[:4], "big") % len(
            self.files
        )
        self.sizes[bucket] += 1
        if self.sizes[bucket] > 200_000:
            raise ValueError("Skewed shape partition")
        self.ids.add(key)
        csv.writer(self.files[bucket]).writerow(row.values())

    def cleanup(self) -> None:
        """Remove staged data after verification."""
        for path in self.paths:
            path.unlink()

    def rows(self, index: int, selected: set[str]) -> list[Record]:
        """Retain every point of exactly the selected shape IDs."""
        with self.paths[index].open(encoding="utf-8", newline="") as stream:
            rows: list[Record] = []
            key = self.headers.index("shape_id")
            count = 0
            for values in csv.reader(stream, strict=True):
                count += 1
                if values[key] in selected:
                    rows.append(
                        {
                            k: v or None
                            for k, v in zip(self.headers, values, strict=True)
                        }
                    )
            if count != self.sizes[index]:
                raise ValueError("Incomplete partition")
            return rows


def _merged(paths: list[Path], output: BinaryIO) -> Commitment:
    digest = sha256()
    previous = b""
    count = 0
    with ExitStack() as stack:
        runs = [stack.enter_context(path.open("rb")) for path in paths]
        for line in merge(*runs):
            if line != previous:
                digest.update(line)
                output.write(line)
                count += 1
                previous = line
    for path in paths:
        path.unlink()
    return Commitment(count, digest.hexdigest())


def checked_graph(
    data: Tables, maps: tuple[Rule, ...], parts: ShapeFiles, output: BinaryIO
) -> tuple[Commitment, ...]:
    """Cross-check both renderers before globally merging each shape rule."""
    active = {required(row, "shape_id") for row in data["SHAPES"]}
    if not active <= parts.ids:
        raise ValueError("Missing partitioned shape")
    targets = {rule.map_id or rule.table: rule for rule in maps}
    runs: dict[int, list[Path]] = {}
    for i, rule in enumerate(maps):
        target = targets[rule.target] if rule.target else None
        if target and target.table == "SHAPES":
            if rule.parent != "shape_id":
                raise ValueError("Unpartitioned parent key")
            if rule.table == "SHAPES" and rule.child != "shape_id":
                raise ValueError("Unpartitioned child key")
            if rule.table != "SHAPES" and [
                m.group(1) for m in re.finditer(r"{([^}]+)}", target.subject)
            ] != ["shape_id"]:
                raise ValueError("Non-key shape reference")
        if rule.table == "SHAPES":
            runs[i] = []

    for index, path in enumerate(parts.paths):
        bucket = {"SHAPES": parts.rows(index, active)}
        for i, files in runs.items():
            run = path.with_suffix(f".{i}.nt")
            with run.open("xb") as stream:
                checked_rule({**data, **bucket}, maps, maps[i], stream)
            files.append(run)
    return tuple(
        _merged(runs[i], output)
        if i in runs
        else checked_rule(data, maps, rule, output)
        for i, rule in enumerate(maps)
    )


def render_shapes(
    data: Data,
    maps: tuple[Rule, ...],
    rule: Rule,
    parts: ShapeFiles,
    output: BinaryIO,
) -> Commitment:
    """Render a fresh complete shape segment over an immutable point population."""
    active = {key for row in data["SHAPES"] if (key := row["shape_id"])}
    if len(active) != len(data["SHAPES"]) or not active <= parts.ids:
        raise ValueError("Invalid shape inventory")
    if rule.target and (rule.child != "shape_id" or rule.parent != "shape_id"):
        raise ValueError("Nonlocal shape join")
    runs: list[Path] = []
    for index, path in enumerate(parts.paths):
        bucket: Data = {**data, "SHAPES": parts.rows(index, active)}
        run = path.with_suffix(".sort")
        with run.open("xb") as stream:
            render_rule(bucket, maps, rule, stream)
        runs.append(run)
    return _merged(runs, output)
