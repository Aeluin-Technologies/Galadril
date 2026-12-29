"""Reproduce the pre-outcome pilot projection from five pinned artifacts.

From the checkout root with the pinned environment and a physical input path:

    PYTHONPATH=benchmarks uv run --offline --no-sync python -m \
        science.cooperation.audits.pilot "$PILOT_DEVELOPMENT" | \
        cmp - benchmarks/science/cooperation/audits/pilot.jsonl
"""

import sys
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from pydantic import TypeAdapter
from science.files import regular_reader

_MAX_ARTIFACT_BYTES = 6_000_000
_DIGESTS = {
    "decisions.jsonl": "198f16f1044263222bcc879360d86fc0b8c6f920e4a90b9ed57695b8cae0a15a",
    "flat.json": "8d595a6eee455eeb7a467525b2202f08c502c99cb34dc16dc01154ebe7ea1422",
    "model.json": "1eb4ad3d76d6dd0cb293e5d40f35cde919681a9ba2ea4207497a3fa521460956",
    "projected.jsonl": "09d2f6a893dc593fb3ed75ffa904af02f6653a3c119d0e047cab9d1d0f1cb184",
    "receipts.jsonl": "8cab99feef172e0ff0bbe62c4e8206dc3a671dbecc0234e2890a17a7a216c72b",
}


@dataclass(frozen=True, slots=True)
class _Decision:
    source: str
    mandate: str
    history: str
    challenged: bool
    scores: dict[str, tuple[float, ...]]
    refusals: dict[str, str]


@dataclass(frozen=True, slots=True)
class _Receipt:
    exact: tuple[float, float, float, float, float]


@dataclass(frozen=True, slots=True)
class Entry:
    """Pilot decisions with only the challenged HGB and LI scores retained."""

    source: str
    mandate: str
    history: str
    challenged: bool
    hgb: tuple[float, ...]
    exact: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class Logistic:
    """Frozen binary pair model used in the numerical parity check."""

    intercept: tuple[float]
    weights: tuple[float, float, float]


def _artifact(root: Path, name: str) -> bytes:
    if name not in _DIGESTS:
        raise ValueError("Unknown pilot artifact")
    with regular_reader(root / name) as stream:
        raw = stream.read(_MAX_ARTIFACT_BYTES + 1)
    if len(raw) > _MAX_ARTIFACT_BYTES:
        raise ValueError("Pilot artifact exceeds size limit")
    if sha256(raw).hexdigest() != _DIGESTS[name]:
        raise ValueError("Unexpected pilot artifact")
    return raw


def export(root: Path) -> bytes:
    """Rebuild the compact fixture without accessing responses or labels.

    The caller selects a local directory. Parent steps, symbolic links,
    non-regular files, oversized inputs and digest mismatches are rejected.
    """
    receipt = TypeAdapter(
        tuple[tuple[str, dict[str, str]], dict[str, tuple[_Receipt, ...]]]
    )
    decisions = TypeAdapter(_Decision)
    entries = TypeAdapter(Entry)
    output = [_artifact(root, name) for name in ("model.json", "flat.json")]
    for projection, raw, record in zip(
        _artifact(root, "projected.jsonl").splitlines(),
        _artifact(root, "decisions.jsonl").splitlines(),
        _artifact(root, "receipts.jsonl").splitlines(),
        strict=True,
    ):
        decision = decisions.validate_json(raw, strict=True)
        (source, _), evidence = receipt.validate_json(record, strict=True)
        if (
            decision.refusals
            or source != sha256(projection).hexdigest()
            or decision.source != source
        ):
            raise ValueError("Incomplete original projection")
        exact = tuple(sum(r.exact[:2]) for r in evidence["challengeL"])
        entry = Entry(
            source,
            decision.mandate,
            decision.history,
            decision.challenged,
            decision.scores["challenge"],
            exact,
        )
        output.append(entries.dump_json(entry))
    return b"\n".join(output) + b"\n"


if __name__ == "__main__":
    sys.stdout.buffer.write(export(Path(sys.argv[1])))
