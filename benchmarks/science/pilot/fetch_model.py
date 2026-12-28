"""Stage the reviewed river scripts in a dedicated public network action."""

import sys
from hashlib import sha256
from pathlib import Path

from science.river_eval.reference import source_pins
from science.store import download

_ROOT = (
    "https://raw.githubusercontent.com/CausalRivers/causalrivers/"
    "a30154fbb9a2e03bae133c643d7e978df63b3766"
)


def stage(directory: Path) -> None:
    """Bound downloads and verify every file before any study imports it."""
    for name, digest in source_pins().items():
        body = bytearray()
        for block in download(f"{_ROOT}/{name}"):
            if len(body) + len(block) > 65536:
                raise ValueError("Oversized reference")
            body.extend(block)
        if sha256(body).hexdigest() != digest:
            raise ValueError(f"Unexpected reference digest for {name}")
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)


if __name__ == "__main__":
    stage(Path(sys.argv[1]))
