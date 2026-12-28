"""Read bounded public archive metadata without extracting or running any member."""

import hashlib
import json
import re
import tarfile
from collections import Counter
from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path, PurePosixPath


@dataclass(frozen=True, slots=True)
class Inventory:
    """Summarize archive layout and CSV column names, never values."""

    size: int
    suffixes: dict[str, int]
    examples: tuple[str, ...]
    headers: dict[str, str]


def regular_files(archive: tarfile.TarFile) -> Iterator[tarfile.TarInfo]:
    """Permit only unique relative regular files, bounded in count and size."""
    seen: set[str] = set()
    total = 0
    for i, member in enumerate(archive):
        name = PurePosixPath(member.name)
        if (
            i >= 1_000_000
            or len(member.name) > 1024
            or name.is_absolute()
            or ".." in name.parts
            or "\\" in member.name
            or not member.name.isprintable()
            or member.size < 0
            or member.issparse()
        ):
            raise ValueError("Invalid archive entry")
        if member.isdir() and not member.size:
            continue
        if not member.isfile() or not name.parts or str(name) in seen:
            raise ValueError("Ambiguous archive entry")
        total += member.size
        if total > 2 << 40:
            raise ValueError("Expanded archive exceeds budget")
        seen.add(str(name))
        yield member


def inspect_archive(path: Path, manifest: Path | None = None) -> Inventory:
    """Inventory a reviewed public archive in one bounded streaming pass."""
    total = 0
    examples: list[str] = []
    layouts: set[str] = set()
    suffixes: Counter[str] = Counter()
    headers: dict[str, str] = {}
    with ExitStack() as stack:
        archive = stack.enter_context(
            tarfile.open(path, "r|xz", bufsize=1 << 20)
        )
        output = (
            stack.enter_context(manifest.open("x", encoding="utf-8"))
            if manifest
            else None
        )
        for member in regular_files(archive):
            total += member.size
            name = PurePosixPath(member.name)
            suffixes[name.suffix] += 1
            shape = re.sub(r"[0-9]+", "#", str(name))
            if shape not in layouts and len(examples) < 60:
                layouts.add(shape)
                examples.append(str(name))
            reader = archive.extractfile(member)
            if reader is None:
                raise ValueError("Unreadable member")
            with reader:
                preview = reader.read(2048)
                digest = hashlib.sha256(preview)
                while chunk := reader.read(1 << 20):
                    digest.update(chunk)
            if output is not None:
                identity = {
                    "member": str(name),
                    "size": member.size,
                    "sha256": digest.hexdigest(),
                }
                output.write(json.dumps(identity, sort_keys=True) + "\n")
            if (
                name.suffix.lower() not in {".csv", ".txt"}
                or len(headers) >= 30
            ):
                continue
            if name.name in headers or b"\n" not in preview:
                continue
            header = (
                preview.partition(b"\n")[0]
                .decode("utf-8-sig", "replace")
                .strip()
            )
            if re.fullmatch(
                r'["a-zA-Z_]["a-zA-Z0-9_]*(?:[,;\t]["a-zA-Z_]["a-zA-Z0-9_]*)+',
                header,
            ):
                headers[name.name] = header
    if not examples:
        raise ValueError("Empty archive")
    return Inventory(total, dict(suffixes), tuple(examples), headers)
