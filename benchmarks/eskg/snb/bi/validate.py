"""Isolated correctness run using archived Umbra validation parameters."""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from eskg.snb.bi.archive import kit, stage
from eskg.snb.bi.load import initialize, update
from eskg.snb.bi.parameters import connect, days, generate
from eskg.snb.bi.reference import cases, compare


def main(mode: str) -> None:
    """Check all archived parameters before provisioning a full disposable SF10 graph."""
    with TemporaryDirectory(dir="/tmp") as directory:
        root = Path(directory)
        scripts = kit(root)
        stage(root, 10, "factors")
        generate(root, scripts)
        validation = cases(root, scripts)
        if mode == "reference_prepare":
            return
        batch = stage(root, 10, "batch")
        with connect(root, "bi.db") as db:
            initialize(db, scripts, batch)
            update(db, scripts, batch, days()[0])
            compare(db, scripts, validation)


if __name__ == "__main__":
    main(sys.argv[1])
