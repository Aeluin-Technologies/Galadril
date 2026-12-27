"""Inventory official BI answers and substitutions on disposable workers."""

import json
import tarfile
import zipfile
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

import pyarrow
from eskg.download import fetch
from eskg.snb.manifest import checked_name


def inventory(root: Path, relative: str) -> None:
    """Inspect public archive metadata in memory, without exposing answer rows."""
    path = root / Path(relative).name
    digest = fetch(
        f"https://datasets.ldbcouncil.org/{relative}", path, max_bytes=128 << 20
    )
    print(
        json.dumps(
            {
                "reference": relative,
                "sha256": digest,
                "size": path.stat().st_size,
            }
        ),
        flush=True,
    )
    names: set[PurePosixPath] = set()
    expanded = 0
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as archive:
            for item in archive.infolist():
                if not item.is_dir():
                    checked_name(item.filename, names)
                    expanded += item.file_size
    else:
        with (
            pyarrow.input_stream(str(path), compression="zstd") as stream,
            tarfile.open(fileobj=stream, mode="r|") as files,
        ):
            for index, entry in enumerate(files):
                if index > 10000 or entry.size < 0:
                    raise ValueError("Answer inventory limit")
                if entry.isdir():
                    continue
                expanded += entry.size
                if (
                    not entry.isfile()
                    or entry.issparse()
                    or expanded > 256 << 20
                ):
                    raise ValueError("Unexpected validation archive")
                checked_name(entry.name, names)
    print(
        json.dumps(
            {
                "reference": relative,
                "entries": len(names),
                "expanded": expanded,
                "examples": [
                    str(name)[:160]
                    for name in sorted(names)[:8] + sorted(names)[-2:]
                ],
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    with TemporaryDirectory(dir="/tmp") as directory:
        inventory(
            Path(directory), "bi-pre-audit/output-sf10-validation-umbra.tar.zst"
        )
        inventory(
            Path(directory), "snb-bi/ldbc-snb-bi-parameters-sf1-to-sf30000.zip"
        )
