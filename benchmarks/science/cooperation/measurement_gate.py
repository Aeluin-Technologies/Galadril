"""Frozen exposure aliases and release controls for the measurement audit only."""

from dataclasses import dataclass
from hashlib import file_digest, sha256
from pathlib import Path
from typing import BinaryIO

BASES = ("A", "AG", "AE", "AGE", "challenge")
GROUPS = tuple(
    tuple(f"{base}_{method}" for base in BASES for method in methods)
    for methods in (
        ("hgb", "draws"),
        ("exact", "fixed"),
        ("independent", "shared"),
    )
)
_MODEL = "1eb4ad3d76d6dd0cb293e5d40f35cde919681a9ba2ea4207497a3fa521460956"
_FLAT = "8d595a6eee455eeb7a467525b2202f08c502c99cb34dc16dc01154ebe7ea1422"


@dataclass(frozen=True, slots=True)
class Pins:
    """Original accepted synthetic evidence, excluding timestamps and costs."""

    frames: str
    receipts: str
    wires: str
    packet: str
    truth: str
    estimates: str

    def verify_inputs(self, home: Path) -> None:
        """Reject a changed surface, altered LI exchange or modified projection."""
        for name, digest in (
            ("model.json", _MODEL),
            ("flat.json", _FLAT),
            ("projected.jsonl", self.frames),
            ("receipts.jsonl", self.receipts),
            ("wires.bin", self.wires),
        ):
            with (home / name).open("rb") as stream:
                if file_digest(stream, "sha256").hexdigest() != digest:
                    raise ValueError(f"Changed synthetic input {name}")

    def require_truth(self, digest: str) -> None:
        """Refuse a change to any original effect, profile, label or oracle."""
        if digest != self.truth:
            raise ValueError("Changed grading cohort")


PINS = {
    "development": Pins(
        "09d2f6a893dc593fb3ed75ffa904af02f6653a3c119d0e047cab9d1d0f1cb184",
        "8cab99feef172e0ff0bbe62c4e8206dc3a671dbecc0234e2890a17a7a216c72b",
        "1a70729848c44f29f2c8b29e0aae2d57b570e4015c8c64f1dfee26386c16c9ba",
        "d46cd4d56ad2115b0e646a1e3e28b9c60008ceb5e18b114657949e3f418daab5",
        "b21c34a991c75a19f500bfedcf4fe084ddb493fad697de39e8ba408bb60be979",
        "e2c526f0564b996467601e75d99da06ad0cc636e731f371f6120fdaa017fce5e",
    ),
    "validation": Pins(
        "e51beb6b45f34943f2ad8dd076cca0c0850982391987f5e82579bbe622de53f5",
        "d3b371c2728b6b20fec8a2f0ef4866659dcb1eefbfd4c9ab7286b20f04597fab",
        "347849c024643a3ef8aa6d11d7f2542846b0b9d1d6b89b6760a45f39d2504278",
        "23fe178f4f782515e577d3263c35ca47c824c9d4125f4ac89cb241d63252458f",
        "a2890697392149d78e0e84309d9b8ad5919efd154adf3d2fab4d4d9a048a9a61",
        "934c52be4b91b3edccc961859b3e4d2a77d0ec050c0e1c8fd227cf5ae54cbd7e",
    ),
    "replication": Pins(
        "76cc61e483680c8e8a4ad49b93b22f97307cd7bf3f6878ce440ce321bca99be3",
        "519273e6961f6d0e89081e564a97ab20082fcad3d6ed561d205d509e2c42bd27",
        "052147d71e8840592e7f1a14d8ed9bebd06f48514a2bf558ce1fe1f9958af39e",
        "f209480000be760ba056f29fff5b8efbcc89d746e8a6c6bb39b1158776dd78c3",
        "83644a71460c1bbc203bd26577813ea379c3456064619ee1e175b683fe8a6652",
        "70641b584f43186e62e7272e9aaf73a4c26fce083597597ade72358cca92783c",
    ),
}


def read_wire(stream: BinaryIO, digest: str) -> bytes:
    """Read exactly one bounded and independently committed T1 batch."""
    header = stream.read(4)
    n = int.from_bytes(header, "big")
    if len(header) != 4 or not 1 <= n <= 24 * 66560:
        raise ValueError("Invalid LI frame length")
    raw = stream.read(n)
    if len(raw) != n or sha256(raw).hexdigest() != digest:
        raise ValueError("Incomplete or substituted LI frame")
    return raw


def verify_schedule(
    group: tuple[str, ...], count: int, trace: list[tuple[int, str]]
) -> None:
    """Reject missing, repeated or rearranged fit acknowledgements."""
    if group not in GROUPS or count not in (100, 200):
        raise ValueError("Unregistered measurement sequence")
    expected = [
        (index, group[(index + offset) % len(group)])
        for index in range(count)
        for offset in range(len(group))
    ]
    if trace != expected:
        raise ValueError("Unpaired measurement fit")
