"""Inventory official VIG output separately from downstream mapping checks."""

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from eskg.gtfs.generated import (
    IMAGE,
    generate,
    inspect_csv,
    verify_counts,
    verify_identity,
)
from eskg.gtfs.source import COMMIT


def main(scale: int) -> None:
    """Emit only public source identity, counts and commitments."""
    with TemporaryDirectory(dir="/tmp") as work:
        path = Path(work) / "madrid.tar"
        generate(path, scale)
        snapshot = inspect_csv(path)
        print(
            json.dumps(
                {
                    "scale": scale,
                    "image": IMAGE,
                    "source": COMMIT,
                    "sha256": snapshot.identities,
                    "counts": snapshot.counts,
                },
                sort_keys=True,
            )
        )
        verify_counts(scale, snapshot.counts)
        verify_identity(scale, snapshot.identities)


if __name__ == "__main__":
    main(int(sys.argv[1]))
