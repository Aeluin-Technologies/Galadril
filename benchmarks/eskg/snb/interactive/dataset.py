"""Materialize only the requested scale and role from the pinned SNB archives."""

import json
import shutil
import tarfile
from pathlib import Path, PurePosixPath

import pyarrow
from eskg.download import fetch
from eskg.snb.manifest import SHA256, SIZES, Workload, archives, checked_name


def materialize(root: Path, scale: int, role: str) -> Path:
    """Stage verified official inputs with independent compressed and expanded limits."""
    relative = archives(Workload.INTERACTIVE, scale)[role]
    size = SIZES[scale][role]
    archive = root / f"{role}.tar.zst"
    if not archive.exists():
        fetch(
            "https://datasets.ldbcouncil.org/" + relative,
            archive,
            max_bytes=size,
            size=size,
            sha256=SHA256[relative],
        )
    dest = root / role
    dest.mkdir()
    seen: set[PurePosixPath] = set()
    expanded = 0
    with (
        pyarrow.input_stream(str(archive), compression="zstd") as stream,
        tarfile.open(fileobj=stream, mode="r|", bufsize=1024**2) as data,
    ):
        for index, member in enumerate(data):
            if (
                index > 128
                or member.size < 0
                or expanded + member.size > 12_000_000_000
            ):
                raise ValueError("SNB member budget exceeded")
            if member.isdir() and not member.size:
                continue
            if not member.isfile() or member.issparse():
                raise ValueError("Invalid SNB member type")
            path = checked_name(member.name, seen)
            expanded += member.size
            if path.parts[0] != Path(relative).name.removesuffix(".tar.zst"):
                raise ValueError("Incorrect SNB dataset root")
            if path.name.startswith(".") or (
                role == "initial"
                and path.parent.name not in ("static", "dynamic")
            ):
                continue
            target = dest.joinpath(*path.parts[1:])
            target.parent.mkdir(parents=True, exist_ok=True)
            file = data.extractfile(member)
            if file is None:
                raise ValueError("Missing SNB entry")
            with file, target.open("xb") as out:
                shutil.copyfileobj(file, out, 1024**2)
    if len(seen) != {"parameters": 39, "updates": 7, "initial": 47}[role]:
        raise ValueError("SNB inventory mismatch")
    print(
        json.dumps(
            {
                "sf": scale,
                "role": role,
                "sha256": SHA256[relative],
                "expanded": expanded,
            }
        ),
        flush=True,
    )
    return dest
