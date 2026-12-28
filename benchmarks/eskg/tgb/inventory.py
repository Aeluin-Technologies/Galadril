"""Capture TGB ZIP identities on public-data BuildBuddy workers."""

import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from eskg.download import fetch
from eskg.tgb.source import (
    MAX_ARCHIVE,
    REGISTRY,
    Dataset,
    header,
    inspect_archive,
)


def main(dataset: Dataset) -> None:
    """Report source digests and schema only, without retaining events."""
    with TemporaryDirectory(dir=os.environ["TEST_TMPDIR"]) as root:
        path = Path(root) / "dataset.zip"
        digest = fetch(dataset.url, path, max_bytes=MAX_ARCHIVE)
        print(
            json.dumps(
                {
                    "registry": REGISTRY,
                    "dataset": dataset,
                    "sha256": digest,
                    "bytes": path.stat().st_size,
                }
            ),
            flush=True,
        )
        with ZipFile(path) as source:
            members = inspect_archive(source, dataset)
            for name in (members.edges, members.types):
                if name is not None:
                    print(
                        json.dumps(
                            {
                                "dataset": dataset,
                                "header": header(source, name),
                                "bytes": source.getinfo(name).file_size,
                            }
                        ),
                        flush=True,
                    )


if __name__ == "__main__":
    main(Dataset(sys.argv[1]))
