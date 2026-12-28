"""Remote public source capture, without executing imported artifacts."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from eskg.download import fetch
from eskg.gtfs.scenarios import matrix
from eskg.gtfs.source import (
    ARCHIVE,
    ARCHIVE_SHA,
    QUERIES,
    inspect_archive,
    inventory,
)

WHEEL = (
    "https://files.pythonhosted.org/packages/82/f7/"
    "9d7c98bcf2c2846d71e55d1028654b0bd79541d30c1a008e8d4da989e26c/"
    "pyoxigraph-0.5.14-cp313-cp313-manylinux_2_28_x86_64.whl"
)
WHEEL_SHA = "28055a09ebdbb0b65af8c52dbf89d472cfae15336d6254004f1c4f839bb27bdb"


def wheel(root: Path) -> Path:
    """Verify the CPython 3.13 GNU/Linux wheel prior to any use."""
    target = root / "engine.whl"
    fetch(WHEEL, target, max_bytes=8_257_261, size=8_257_261, sha256=WHEEL_SHA)
    return target


def main() -> None:
    """Check that the pinned Git object set and wheel are accessible."""
    with TemporaryDirectory(dir=os.environ["TEST_TMPDIR"]) as directory:
        root = Path(directory)
        archive = root / "gtfs.zip"
        digest = fetch(ARCHIVE, archive, max_bytes=64 << 20, sha256=ARCHIVE_SHA)
        members = inspect_archive(archive, inventory())
        print(
            "GTFS source",
            digest,
            archive.stat().st_size,
            len(members),
            flush=True,
        )
        print("Queries", len(QUERIES), "cells", len(set(matrix())), flush=True)
        with ZipFile(wheel(root)) as package:
            print(
                "Oxigraph",
                WHEEL_SHA,
                [m for m in package.namelist() if m.endswith(".so")],
            )


if __name__ == "__main__":
    main()
