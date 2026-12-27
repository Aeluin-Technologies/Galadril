"""Execute one isolated IncRML fixture inventory or reviewed replay on BuildBuddy."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from itertools import chain
from pathlib import Path
from tempfile import TemporaryDirectory

from eskg.download import fetch
from eskg.incrml.agreement import EXPECTED, verify
from eskg.incrml.bridge import latest, transcript
from eskg.incrml.catalog import SERIES, Artifact, Series
from eskg.incrml.controls import cases, validate_scenario
from eskg.incrml.inventory import inspect_archive
from eskg.incrml.materialize import (
    Snapshot,
    match_sources,
    replay,
    replay_stream,
)
from eskg.incrml.measure import Clock, Measurement
from eskg.incrml.probe import probe
from eskg.incrml.ranges import acquire
from eskg.incrml.release import PROFILES, Capture, Profile
from eskg.incrml.report import record
from eskg.incrml.source import Archive, Plan, extract
from eskg.incrml.weather import History, diagnostics, recover


def _acquire(
    root: Path, name: str, metadata: Artifact, pin: str | None
) -> Path:
    path = root / name
    digest = (
        acquire(path, metadata, pin)
        if metadata.size > (256 << 20)
        else fetch(
            f"https://zenodo.org/records/10171157/files/{name}?download=1",
            path,
            size=metadata.size,
            md5=metadata.md5,
            max_bytes=metadata.size,
            sha256=pin,
        )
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


def _from_plan(series: Series, root: Path) -> tuple[Snapshot, ...]:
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
    return match_sources(
        _load(root, first, plan.all_versions, plan, series.count),
        _load(root, second, plan.changes, plan, series.count),
        series.count,
    )


def _from_profile(
    series: Series,
    root: Path,
    profile: Profile,
    *,
    source_only: bool,
    by_board: bool = False,
) -> tuple[tuple[Snapshot, ...], Measurement, str]:
    def load(
        artifact: tuple[str, Artifact], pin: str, *, project: bool
    ) -> tuple[Capture, Measurement]:
        name, metadata = artifact
        path = _acquire(root, name, metadata, pin)
        clock = Clock()
        captured = profile.read(
            path, series.count, project=project, by_board=by_board
        )
        timing = clock.finish(0)
        print(
            json.dumps(
                {
                    "preparation": name,
                    "wall_ns": timing.wall_ns,
                    "cpu_ns": timing.cpu_ns,
                }
            ),
            flush=True,
        )
        path.unlink()
        return captured, timing

    first, second = series.files()
    if source_only:
        baseline, projected = load(second, profile.changes, project=True)
    else:
        baseline, projected = load(first, profile.require_all(), project=True)
        paired, _ = load(second, profile.changes, project=False)
        if baseline.manifest != paired.manifest:
            raise ValueError(
                "Selected source bytes or timestamps disagree across archive pair"
            )
    canonical = json.dumps(baseline.manifest, separators=(",", ":")).encode(
        "ascii"
    )
    print(
        json.dumps(
            {
                "source_manifest_sha256": hashlib.sha256(canonical).hexdigest(),
                "selected_sources": len(baseline.manifest),
                "paired": not source_only,
            }
        ),
        flush=True,
    )
    return baseline.history, projected, hashlib.sha256(canonical).hexdigest()


def _charged(base: Measurement, extra: list[Measurement]) -> Measurement:
    samples = [base, *extra]

    def total(values: list[int | None]) -> int | None:
        return (
            None
            if None in values
            else sum(value for value in values if value is not None)
        )

    return Measurement(
        sum(x.wall_ns for x in samples),
        sum(x.cpu_ns for x in samples),
        max(x.process_peak_rss_kib for x in samples),
        sum(x.written for x in samples),
        total([x.process_write_bytes for x in samples]),
        total([x.process_writes for x in samples]),
    )


def _weather(
    history: tuple[Snapshot, ...],
    root: Path,
    series: Series,
    timing: list[Measurement],
) -> Iterator[Snapshot]:
    source = History()
    previous: Snapshot | None = None
    for capture in history:
        started = Clock()
        state: dict[bytes, bytes] = {}
        source.project(recover(root, capture.records[b"release"]), state)
        current = Snapshot(capture.version, state)
        if previous is not None:
            validate_scenario(series, (previous, current))
        previous = current
        timing.append(started.finish(0))
        yield current


def _materialize(
    series: Series, root: Path, *, source_only: bool, trial: int
) -> None:
    profile = PROFILES.get(series.prefix)
    if source_only and profile is None:
        raise ValueError("Source replay requires a pinned profile")
    clock = Clock()
    preparation: Measurement | None = None
    if profile:
        history, preparation, _ = _from_profile(
            series, root, profile, source_only=source_only
        )
    else:
        history = _from_plan(series, root)
    if series.prefix != "KMI":
        validate_scenario(series, history)
    admission = clock.finish(0)
    output = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"])
    label = series.prefix + ("-source" if source_only else "")
    name = f"{label}-natural"
    if series.prefix == "KMI":
        if preparation is None:
            raise ValueError("Missing weather capture")
        projection: list[Measurement] = []
        cursor = _weather(history, root, series, projection)
        base = next(cursor)
        results = replay_stream(
            chain((base,), cursor), root, series.count, trial
        )
        preparation = _charged(preparation, projection)
        admission = _charged(admission, projection)
    else:
        base = history[0]
        results = replay(history, root, trial)
    record(
        output / f"{name}.jsonl",
        name,
        results,
        preparation=preparation,
        admission=admission,
    )
    for control in cases(base, series.prefix):
        name = f"{label}-controlled-{control.kind}-{control.rate}"
        with TemporaryDirectory(dir=root) as child:
            rows = replay((base, control.after), Path(child), trial)
            record(output / f"{name}.jsonl", name, rows)


def main(prefix: str, action: str, trial: int = 0) -> None:
    """Only permit fixed-series inventory or a preapproved replay plan."""
    series = next(s for s in SERIES if s.prefix == prefix)
    available = shutil.disk_usage("/tmp").free
    if available < (256 << 20) + max(file.size for _, file in series.files()):
        raise RuntimeError("Insufficient worker scratch for IncRML archive")
    with TemporaryDirectory(dir="/tmp") as root:
        if action == "source_bridge" and prefix in {"VVC", "KMI"}:
            profile = PROFILES[prefix]
            history, _, manifest = _from_profile(
                series,
                Path(root),
                profile,
                source_only=True,
                by_board=prefix == "VVC",
            )
            if prefix == "KMI":
                history = tuple(
                    latest(frame)
                    for frame in _weather(
                        history, Path(root), series, list[Measurement]()
                    )
                )
            subprocess.run(
                [sys.argv[4], prefix, manifest, profile.changes],
                input=transcript(history),
                timeout=1200,
                check=True,
            )
            return
        if action == "bridge" and prefix in {"NMBS", "BlueBike"}:
            profile = PROFILES[prefix]
            history, _, _ = _from_profile(
                series, Path(root), profile, source_only=False
            )
            subprocess.run(
                [sys.argv[4], prefix, profile.require_all(), profile.changes],
                input=transcript(history),
                timeout=1200,
                check=True,
            )
            return
        if action == "keys" and prefix == "KMI":
            name, metadata = series.files()[1]
            diagnostics(
                _acquire(Path(root), name, metadata, PROFILES[prefix].changes)
            )
            return
        if action == "agreement":
            name, metadata = series.files()[0]
            path = _acquire(
                Path(root), name, metadata, PROFILES[prefix].require_all()
            )
            table, expected = EXPECTED[prefix]
            verify(path, series.count, table, expected)
            return
        if action == "all_inventory":
            name, metadata = series.files()[0]
            _acquire(Path(root), name, metadata, None)
            return
        if action == "inventory":
            _inventory(series, Path(root))
        elif action == "probe":
            name, metadata = series.files()[1]
            probe(_acquire(Path(root), name, metadata, None))
        elif action in {"replay", "source"} and not prefix.startswith("GTFS"):
            print(
                json.dumps({"trial": trial, "order_seed": "incrml-v1"}),
                flush=True,
            )
            _materialize(
                series, Path(root), source_only=action == "source", trial=trial
            )
        else:
            raise ValueError("Unknown IncRML action")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 0)
