"""Remote SNB intake. Never materialize or execute an unverified archive."""

import json
import os
import shutil
import sys
import tarfile
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import BinaryIO

import pyarrow
from eskg.download import fetch
from eskg.snb.manifest import (
    SHA256,
    SIZES,
    Workload,
    archives,
    checked_name,
    scratch,
)


def inventory(stream: BinaryIO) -> tuple[int, int, list[str]]:
    """Bound and inspect the regular member set without extracting paths."""
    seen: set[PurePosixPath] = set()
    total = 0
    with tarfile.open(fileobj=stream, mode="r|", bufsize=1024**2) as archive:
        for index, entry in enumerate(archive):
            if index >= 100_000 or total + entry.size > 128 * 1024**3:
                raise ValueError("SNB archive exceeds inspection budget")
            if entry.isdir() and entry.size == 0:
                continue
            if not entry.isfile() or entry.issparse() or entry.size < 0:
                raise ValueError("Unsupported SNB archive member")
            checked_name(entry.name, seen)
            total += entry.size
    if not total:
        raise ValueError("Empty SNB input")
    return len(seen), total, sorted(str(p) for p in seen)[:4]


def capture(workload: Workload, scale: int) -> None:
    """Record hashes and cardinalities as a prerequisite to the official driver."""
    for role, relative in archives(workload, scale).items():
        size = SIZES[scale][role]
        capacities = {
            base: shutil.disk_usage(base).free
            for base in (os.environ["TEST_TMPDIR"], "/tmp")
        }
        print(
            json.dumps({"available_bytes": list(capacities.values())}),
            flush=True,
        )
        with TemporaryDirectory(
            dir=scratch(capacities, size + 64 * 1024**2)
        ) as root:
            path = Path(root) / "input.tar.zst"
            digest = fetch(
                f"https://datasets.ldbcouncil.org/{relative}",
                path,
                size=size,
                sha256=SHA256[relative],
                max_bytes=size,
            )
            print(
                json.dumps(
                    {"input": relative, "sha256": digest, "bytes": size}
                ),
                flush=True,
            )
            with pyarrow.input_stream(str(path), compression="zstd") as stream:
                count, expanded, sample = inventory(stream)
            print(
                json.dumps(
                    {
                        "role": role,
                        "sf": scale,
                        "members": count,
                        "expanded": expanded,
                        "sample": sample,
                    }
                ),
                flush=True,
            )


if __name__ == "__main__":
    capture(Workload(sys.argv[1]), int(sys.argv[2]))
