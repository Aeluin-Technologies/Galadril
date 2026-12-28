"""Bounded capture of official Graphalytics archives without tar extraction."""

import re
import shutil
import tarfile
from pathlib import Path, PurePosixPath
from typing import BinaryIO

import pyarrow
from eskg.download import fetch

CATALOG = "https://datasets.ldbcouncil.org/graphalytics/"
GRAPHS = frozenset(
    {
        "cit-Patents",
        "graph500-23",
        "kgs",
        "datagen-7_5-fb",
        "test-sssp-directed",
        "test-sssp-undirected",
    }
)
MAX_BYTES = 8 * 1024**3


def unpack(stream: BinaryIO, directory: Path) -> None:
    """Copy bounded regular files by unique basename into a new workspace."""
    remaining = MAX_BYTES
    with tarfile.open(fileobj=stream, mode="r|", bufsize=1024**2) as archive:
        for count, item in enumerate(archive, start=1):
            path = PurePosixPath(item.name)
            if count > 64 or path.is_absolute() or ".." in path.parts:
                raise ValueError("Invalid archive path or member count")
            if item.isdir() and not item.size:
                continue
            if (
                not item.isfile()
                or item.issparse()
                or not re.fullmatch(
                    r"[a-zA-Z0-9_-][a-zA-Z0-9._-]{0,180}", path.name
                )
                or not 0 <= item.size <= remaining
            ):
                raise ValueError("Unsupported archive member")
            remaining -= item.size
            destination = directory / path.name
            if destination.exists():
                raise ValueError("Duplicate archive member")
            reader = archive.extractfile(item)
            if reader is None:
                raise ValueError("Missing member bytes")
            with reader, destination.open("xb") as target:
                shutil.copyfileobj(reader, target, length=1024**2)
            if destination.stat().st_size != item.size:
                raise ValueError("Incomplete member")
    if remaining == MAX_BYTES:
        raise ValueError("Empty archive")


def acquire(graph: str, root: Path, pin: str | None = None) -> str:
    """Capture a catalogue archive, checking an approved digest when supplied."""
    if graph not in GRAPHS:
        raise ValueError("Unknown catalogue graph")
    archive = root / "graph.tar.zst"
    digest = fetch(
        f"{CATALOG}{graph}.tar.zst",
        archive,
        max_bytes=512 * 1024**2,
        sha256=pin,
    )
    destination = root / "members"
    destination.mkdir()
    with pyarrow.input_stream(str(archive), compression="zstd") as stream:
        unpack(stream, destination)
    return digest
