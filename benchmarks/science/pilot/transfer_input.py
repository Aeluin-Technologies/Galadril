"""One trusted projection per networkless action. Never disclose a station ID."""

import json
import sys
from pathlib import Path

from science.pilot.transfer_cut import roster, windows


def project_role(source: Path, region: str, role: str) -> None:
    """Emit either anonymous windows or the sealed reference, never both."""
    pairs = roster(source, region)
    if role == "reference":
        for i, pair in enumerate(pairs):
            print(i, pair.block, pair.truth, sep="\t")
        return
    if role not in ("current", "history"):
        raise ValueError("Invalid transfer role")
    data = windows(source, region, pairs, history=role == "history")
    for i, rows in enumerate(data):
        print(json.dumps({"index": i, "rows": rows}, allow_nan=False))


if __name__ == "__main__":
    _, release, population, task = sys.argv
    project_role(Path(release), population, task)
