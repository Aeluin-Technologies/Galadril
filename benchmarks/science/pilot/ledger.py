"""Exact stream inventories for the historical scientific pilot."""

import re
from collections.abc import Sequence
from hashlib import file_digest
from pathlib import Path
from typing import BinaryIO


def mismatches(
    manifest: str, files: Sequence[Path], *, evidence: BinaryIO | None = None
) -> list[str]:
    """List byte differences after rejecting an incomplete or ambiguous cut."""
    expected: dict[str, str] = {}
    for line in manifest.splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  \./([a-z0-9.-]+)", line)
        if not match or match[2] in expected:
            raise ValueError("Invalid pilot manifest")
        expected[match[2]] = match[1]
    observed = {path.name: path for path in files}
    if (
        not expected
        or len(observed) != len(files)
        or observed.keys() != expected.keys()
    ):
        raise ValueError("Changed pilot inventory")
    changed: list[str] = []
    receipts: list[str] = []
    for name in sorted(expected):
        with observed[name].open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
            receipts.append(f"{digest}  ./{name}\n")
            if digest != expected[name]:
                changed.append(name)
    if evidence is not None:
        evidence.write("".join(receipts).encode("ascii"))
    return changed
