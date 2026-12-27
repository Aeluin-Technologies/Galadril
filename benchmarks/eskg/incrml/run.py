"""Execute one isolated IncRML fixture inventory or reviewed replay on BuildBuddy."""

import hashlib
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from eskg.download import fetch
from eskg.incrml.catalog import SERIES, Artifact, Series
from eskg.incrml.controls import cases, validate_scenario
from eskg.incrml.inventory import inspect_archive
from eskg.incrml.materialize import Snapshot, match_sources, replay
from eskg.incrml.measure import Clock
from eskg.incrml.report import record
from eskg.incrml.source import Archive, Plan, extract


def _acquire(
    root: Path, name: str, metadata: Artifact, pin: str | None
) -> Path:
    path = root / name
    digest = fetch(
        f"https://zenodo.org/records/10171157/files/{name}?download=1",
        path,
        size=metadata.size,
        md5=metadata.md5,
        max_bytes=metadata.size,
        sha256=pin,
    )
    print(json.dumps({"archive": name, "sha256": digest}), flush=True)
    return path


def _inventory(series: Series, root: Path) -> None:
    for name, metadata in series.files():
        if series.prefix == "GTFS-Scale-1" and "CHANGE" in name:
            continue
        path = _acquire(root, name, metadata, None)
        output = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"])
        data = inspect_archive(path, output / f"{name}.jsonl")
        print(
            json.dumps(
                {
                    "archive": name,
                    "bytes": data.size,
                    "suffixes": data.suffixes,
                    "paths": data.examples,
                    "headers": data.headers,
                },
                sort_keys=True,
            ),
            flush=True,
        )
        path.unlink()


def _load(
    root: Path,
    artifact: tuple[str, Artifact],
    archive: Archive,
    plan: Plan,
    count: int,
) -> tuple[Snapshot, ...]:
    name, metadata = artifact
    path = _acquire(root, name, metadata, archive.sha256)
    clock = Clock()
    rows = extract(path, archive, plan.tables, count)
    timing = clock.finish(0)
    print(
        json.dumps(
            {
                "preparation": name,
                "wall_ns": timing.wall_ns,
                "cpu_ns": timing.cpu_ns,
            }
        )
    )
    path.unlink()
    return rows


def _materialize(series: Series, root: Path) -> None:
    lock = Path(__file__).with_name(f"{series.prefix}.plan.json")
    if not lock.is_file() or lock.stat().st_size > 128 << 20:
        raise ValueError(
            "Missing or oversize independently reviewed release plan"
        )
    content = lock.read_bytes()
    plan = Plan.model_validate_json(content)
    if plan.prefix != series.prefix:
        raise ValueError("Plan belongs to a different source")
    plan.check_pair()
    print(json.dumps({"plan_sha256": hashlib.sha256(content).hexdigest()}))
    first, second = series.files()
    history = match_sources(
        _load(root, first, plan.all_versions, plan, series.count),
        _load(root, second, plan.changes, plan, series.count),
        series.count,
    )
    validate_scenario(series, history)
    output = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"])
    name = f"{series.prefix}-natural"
    record(output / f"{name}.jsonl", name, replay(history, root))
    for control in cases(history[0], series.prefix):
        name = f"{series.prefix}-controlled-{control.kind}-{control.rate}"
        with TemporaryDirectory(dir=root) as child:
            rows = replay((history[0], control.after), Path(child))
            record(output / f"{name}.jsonl", name, rows)


def main(prefix: str, action: str) -> None:
    """Only permit fixed-series inventory or a preapproved replay plan."""
    series = next(s for s in SERIES if s.prefix == prefix)
    with TemporaryDirectory(dir=os.environ["TEST_TMPDIR"]) as root:
        if action == "inventory":
            _inventory(series, Path(root))
        elif action == "replay" and not prefix.startswith("GTFS"):
            _materialize(series, Path(root))
        else:
            raise ValueError("Unknown IncRML action")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
