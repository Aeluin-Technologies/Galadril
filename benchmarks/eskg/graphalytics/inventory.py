"""Inventory release pins and public Graphalytics descriptors on remote workers."""

import hashlib
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from eskg.graphalytics.archive import acquire


def inventory(graph: str) -> None:
    """Report transport and content identities without logging data rows."""
    with TemporaryDirectory() as work:
        root = Path(work)
        digest = acquire(graph, root)
        print(graph, digest, flush=True)
        for path in sorted((root / "members").iterdir()):
            with path.open("rb") as stream:
                pin = hashlib.file_digest(stream, "sha256").hexdigest()
            with path.open("rb") as stream:
                columns = len(stream.readline(1024).split())
            print(path.name, path.stat().st_size, pin, columns, flush=True)
            if path.suffix == ".properties" and path.stat().st_size <= 16384:
                print(
                    json.dumps(
                        [
                            line
                            for line in path.read_text().splitlines()
                            if line.strip().startswith("graph.")
                        ]
                    ),
                    flush=True,
                )


if __name__ == "__main__":
    for name in sys.argv[1:]:
        inventory(name)
