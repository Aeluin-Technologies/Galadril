"""Fixed release coordinates for the synthetic study custodian alone."""

import re
from hashlib import sha256
from pathlib import Path

_COMMITMENT = "dc851c8e2bedcd59bf84a401df644e9f02bf59672499421877f0a49e8b542d79"


def read_seed(line: bytes, digest: str) -> bytes:
    """Reject ambiguous seed encodings and any deviation from the freeze."""
    if not re.fullmatch(rb"[0-9a-f]{64}\n", line):
        raise ValueError("Invalid experiment seed encoding")
    key = bytes.fromhex(line.decode("ascii"))
    if sha256(key).hexdigest() != digest:
        raise ValueError("Mismatched experiment seed commitment")
    return key


def coordinates(label: str) -> tuple[str, int, bytes]:
    """Admit only the two development jobs or the full validation series."""
    if label in ("2", "100"):
        return "development", int(label), b"public development tests only!!!"
    if label != "validation":
        raise ValueError("Unregistered release")
    fixture = Path("benchmarks/science/cooperation/validation.seed")
    with fixture.open("rb") as stream:
        return "validation", 200, read_seed(stream.read(66), _COMMITMENT)
