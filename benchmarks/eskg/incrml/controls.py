"""Generate deterministic synthetic controls on a copied real projection."""

import hashlib
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import pairwise

from eskg.incrml.catalog import Series
from eskg.incrml.materialize import Snapshot


@dataclass(frozen=True, slots=True)
class Control:
    """One independent stress case identified by operation and nominal rate."""

    kind: str
    rate: int
    after: Snapshot


def _rank(*parts: bytes) -> bytes:
    digest = hashlib.sha256()
    for part in (b"incrml-projection-v1", *parts):
        digest.update(len(part).to_bytes(8, "big"))
        digest.update(part)
    return digest.digest()


def cases(base: Snapshot, population: str = "fixture") -> Iterator[Control]:
    """Rank base keys once per edit type, then round the requested counts half up."""
    if not base.records:
        raise ValueError("Empty denominator for controlled edits")
    for kind in ("insert", "modify", "delete", "mixed"):
        order = sorted(
            base.records,
            key=lambda key: (
                _rank(population.encode(), kind.encode(), key),
                key,
            ),
        )
        for rate in (0, 1, 5, 25, 50, 75, 100):
            count = (len(order) * rate + 50) // 100
            state = dict(base.records)
            for position, key in enumerate(order[:count]):
                operation = (
                    ("insert", "modify", "delete")[position % 3]
                    if kind == "mixed"
                    else kind
                )
                if operation == "insert":
                    fresh = b"\x00insert/" + key
                    if fresh in base.records:
                        raise ValueError(
                            "Synthetic identity conflicts with source"
                        )
                    state[fresh] = base.records[key]
                elif operation == "modify":
                    state[key] = b"\x00modify/" + base.records[key]
                else:
                    del state[key]
            yield Control(kind, rate, Snapshot(base.version + 1, state))


def validate_scenario(series: Series, history: tuple[Snapshot, ...]) -> None:
    """Reject projections that violate the advertised operation classes."""
    if series.prefix not in {"VVC", "KMI"}:
        return
    for previous, current in pairwise(history):
        for key, old in previous.records.items():
            value = current.records.get(key)
            if value is None:
                if series.prefix == "KMI":
                    raise ValueError("Historical observation disappeared")
            elif value != old:
                raise ValueError("Immutable observation changed")
