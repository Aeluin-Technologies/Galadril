"""Fixed release coordinates for the synthetic study custodian alone."""

import re
from hashlib import sha256
from pathlib import Path

_DEVELOPMENT = b"public development tests only!!!"
_COMMITMENT = "dc851c8e2bedcd59bf84a401df644e9f02bf59672499421877f0a49e8b542d79"


def read_seed(line: bytes, digest: str) -> bytes:
    """Reject ambiguous seed encodings and any deviation from the freeze."""
    if not re.fullmatch(rb"[0-9a-f]{64}\n", line):
        raise ValueError("Invalid experiment seed encoding")
    key = bytes.fromhex(line.decode("ascii"))
    if sha256(key).hexdigest() != digest:
        raise ValueError("Mismatched experiment seed commitment")
    return key


def smoke_coordinates() -> tuple[str, int, bytes]:
    """Return the single public split, index and key without a size option."""
    return "development", 0, _DEVELOPMENT


def coordinates(label: str) -> tuple[str, int, bytes]:
    """Admit only complete statistical series, never an integration sample."""
    if label == "100":
        return "development", 100, _DEVELOPMENT
    if label != "validation":
        raise ValueError("Unregistered release")
    fixture = Path("benchmarks/science/cooperation/validation.seed")
    with fixture.open("rb") as stream:
        return "validation", 200, read_seed(stream.read(66), _COMMITMENT)


def replication(line: bytes) -> tuple[str, int, bytes]:
    """Admit only the complete new validation series committed in REPLICATION.md.

    Raises:
        ValueError: If the synthetic fixture or its encoding differs.
    """
    digest = "7adfb8827d265bf62ec6109990f2fbb8512c1ce16033b3abb0a35c5510f9fdca"
    return "validation", 200, read_seed(line, digest)
