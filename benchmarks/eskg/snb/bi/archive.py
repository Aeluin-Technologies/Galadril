"""Authenticated BI source kit and bounded extraction of pinned CSV and factors."""

import gzip
import json
import re
import shutil
import tarfile
from pathlib import Path, PurePosixPath

import pyarrow
from eskg.download import fetch
from eskg.snb.manifest import SHA256, SIZES, Workload, archives, checked_name

REVISION = "47dd38b40844ecdb0e42e5a610c369535304786d"
_LIMITS = {
    (1, "batch"): (1482, 320340234),
    (10, "batch"): (1743, 3200645312),
    (1, "factors"): (70, 10633243),
    (10, "factors"): (70, 48310946),
}


def kit(directory: Path) -> dict[str, str]:
    """Use only the reviewed SQL templates from the fixed Apache-2.0 kit."""
    path = directory / "kit.tar.gz"
    fetch(
        f"https://codeload.github.com/ldbc/ldbc_snb_bi/tar.gz/{REVISION}",
        path,
        size=112380,
        max_bytes=112380,
        sha256="8c346bdb955fe42555b277e79b1bc1a2b7611b491c9ac18bbcdc44742e15583f",
    )
    scripts: dict[str, str] = {}
    seen: set[PurePosixPath] = set()
    with tarfile.open(path, "r:gz") as archive:
        for entry in archive:
            if not entry.isfile():
                continue
            name = checked_name(entry.name, seen).relative_to(
                f"ldbc_snb_bi-{REVISION}"
            )
            if name.suffix != ".sql" or name.parts[0] not in (
                "umbra",
                "paramgen",
            ):
                continue
            reader = archive.extractfile(entry)
            if reader is None or entry.size > 100_000:
                raise ValueError("Invalid reference SQL")
            with reader:
                scripts[str(name)] = reader.read().decode("utf-8")
    return scripts


def member_path(name: PurePosixPath, scale: int, role: str) -> PurePosixPath:
    """Match the exact generated layout and exclude arbitrary path components."""
    if role == "batch":
        prefix = f"bi-sf{scale}-composite-projected-fk/graphs/csv/bi/composite-projected-fk"
        extension = ".csv.gz"
    elif role == "factors":
        prefix = f"factors-sf{scale}/parquet/raw/composite-merged-fk"
        extension = ".parquet"
    else:
        raise ValueError("Unknown input family")
    item = name.relative_to(prefix)
    if not item.parts or any(
        p in {".", ".."} or not re.fullmatch(r"[a-zA-Z0-9._=-]+", p)
        for p in item.parts
    ):
        raise ValueError("Invalid path")
    if item.name != "_SUCCESS" and not (
        item.name.startswith("part-") and item.name.endswith(extension)
    ):
        raise ValueError("Unexpected BI payload")
    return item


def stage(root: Path, scale: int, role: str) -> Path:
    """Retain compressed members on the worker, checking inventories exactly."""
    count, expanded = _LIMITS[scale, role]
    relative = archives(Workload.BI, scale)[role]
    size = SIZES[scale][role]
    if shutil.disk_usage(root).free < size + expanded + (1 << 30):
        raise ValueError("Insufficient worker disk")
    path = root / f"{role}.tar.zst"
    fetch(
        f"https://datasets.ldbcouncil.org/{relative}",
        path,
        size=size,
        max_bytes=size,
        sha256=SHA256[relative],
    )
    dest = root / role
    seen: set[PurePosixPath] = set()
    total = 0
    with (
        pyarrow.input_stream(str(path), compression="zstd") as stream,
        tarfile.open(fileobj=stream, mode="r|", bufsize=1 << 20) as archive,
    ):
        for index, entry in enumerate(archive):
            if index >= 10000:
                raise ValueError("BI archive entry bound exceeded")
            if entry.isdir() and entry.size == 0:
                continue
            total += entry.size
            if (
                not entry.isfile()
                or entry.issparse()
                or entry.size < 0
                or total > expanded
            ):
                raise ValueError("Invalid BI input")
            name = checked_name(entry.name, seen)
            member = member_path(name, scale, role)
            output = dest / member
            output.parent.mkdir(exist_ok=True, parents=True)
            reader = archive.extractfile(entry)
            if reader is None:
                raise ValueError("Unreadable BI input")
            with reader, output.open("xb") as file:
                shutil.copyfileobj(reader, file, 1 << 20)
    if (len(seen), total) != (count, expanded):
        raise ValueError("Incomplete BI archive")
    path.unlink()
    print(
        json.dumps(
            {"input": relative, "sha256": SHA256[relative], "expanded": total}
        ),
        flush=True,
    )
    return dest


def layout(batch: Path) -> dict[str, str]:
    """Read one bounded header for each update and initial relation."""
    headers: dict[str, str] = {}
    for part in sorted(batch.rglob("*.csv.gz")):
        name = "/".join(part.relative_to(batch).parts[:3])
        if name not in headers:
            with gzip.open(part, "rt", encoding="utf-8") as file:
                headers[name] = file.readline(512).strip()
    return headers
