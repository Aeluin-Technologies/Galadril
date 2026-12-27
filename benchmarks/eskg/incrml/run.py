"""Execute one isolated IncRML fixture inventory or reviewed replay on BuildBuddy."""

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from eskg.download import fetch
from eskg.incrml.catalog import SERIES, Artifact, Series
from eskg.incrml.controls import cases, validate_scenario
from eskg.incrml.inventory import inspect_archive
from eskg.incrml.materialize import Snapshot, match_sources, replay
from eskg.incrml.measure import Clock, Measurement
from eskg.incrml.probe import probe
from eskg.incrml.ranges import acquire
from eskg.incrml.release import PROFILES, Capture, Profile
from eskg.incrml.report import record
from eskg.incrml.source import Archive, Plan, extract
from eskg.incrml.weather import diagnostics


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
    series: Series, root: Path, profile: Profile, *, source_only: bool
) -> tuple[tuple[Snapshot, ...], Measurement]:
    def load(
        artifact: tuple[str, Artifact], pin: str, *, project: bool
    ) -> tuple[Capture, Measurement]:
        name, metadata = artifact
        path = _acquire(root, name, metadata, pin)
        clock = Clock()
        captured = profile.read(path, series.count, project=project)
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
    return baseline.history, projected


def _materialize(series: Series, root: Path, *, source_only: bool) -> None:
    profile = PROFILES.get(series.prefix)
    if source_only and profile is None:
        raise ValueError("Source replay requires a pinned profile")
    clock = Clock()
    preparation: Measurement | None = None
    if profile:
        history, preparation = _from_profile(
            series, root, profile, source_only=source_only
        )
    else:
        history = _from_plan(series, root)
    validate_scenario(series, history)
    admission = clock.finish(0)
    output = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"])
    label = series.prefix + ("-source" if source_only else "")
    name = f"{label}-natural"
    record(
        output / f"{name}.jsonl",
        name,
        replay(history, root),
        preparation=preparation,
        admission=admission,
    )
    for control in cases(history[0], series.prefix):
        name = f"{label}-controlled-{control.kind}-{control.rate}"
        with TemporaryDirectory(dir=root) as child:
            rows = replay((history[0], control.after), Path(child))
            record(output / f"{name}.jsonl", name, rows)


def main(prefix: str, action: str) -> None:
    """Only permit fixed-series inventory or a preapproved replay plan."""
    series = next(s for s in SERIES if s.prefix == prefix)
    available = shutil.disk_usage("/tmp").free
    if available < (256 << 20) + max(file.size for _, file in series.files()):
        raise RuntimeError("Insufficient worker scratch for IncRML archive")
    with TemporaryDirectory(dir="/tmp") as root:
        if action == "keys" and prefix == "KMI":
            name, metadata = series.files()[1]
            diagnostics(
                _acquire(Path(root), name, metadata, PROFILES[prefix].changes)
            )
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
            _materialize(series, Path(root), source_only=action == "source")
        else:
            raise ValueError("Unknown IncRML action")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
