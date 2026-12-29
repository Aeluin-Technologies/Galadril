"""A complete decision or an explicit refusal for each registered slot."""

import re
from dataclasses import dataclass

from pydantic import TypeAdapter
from science.cooperation.factorial import ARMS

NAMES: tuple[str, ...] = (*ARMS, "matched", "challenge", "challengeL", "exact")


@dataclass(frozen=True, slots=True)
class Block:
    """Pre-outcome decisions and references to separately retained receipts."""

    source: str
    mandate: str
    history: str
    challenged: bool
    scores: dict[str, tuple[float, ...]]
    refusals: dict[str, str]
    costs: dict[str, int]

    def serialize(self) -> bytes:
        """Fix the decision bytes prior to opening any response."""
        return _CODEC.dump_json(self) + b"\n"

    def verify(self, source: str) -> None:
        """Reject omitted, repeated, out-of-range or transplanted decisions."""
        if (
            self.source != source
            or not all(
                re.fullmatch("[0-9a-f]{64}", s)
                for s in (source, self.mandate, self.history)
            )
            or set(self.scores) | set(self.refusals) != set(NAMES)
            or set(self.scores) & set(self.refusals)
            or any(
                len(row) != 24 or not all(0 <= p <= 1 for p in row)
                for row in self.scores.values()
            )
            or any(
                reason not in ("provider_error", "context_error")
                for reason in self.refusals.values()
            )
            or any(v < 0 for v in self.costs.values())
            or self.scores.get("AGE") != self.scores.get("matched")
        ):
            raise ValueError("Invalid paired decisions")


_CODEC = TypeAdapter(Block)


def read_blocks(raw: bytes, expected: tuple[str, ...]) -> tuple[Block, ...]:
    """Bind canonical ordered blocks to independent source commitments."""
    if not expected or len(set(expected)) != len(expected):
        raise ValueError("Invalid source roster")
    result: list[Block] = []
    for line, source in zip(
        raw.splitlines(keepends=True), expected, strict=True
    ):
        item = _CODEC.validate_json(line, strict=True)
        if item.serialize() != line:
            raise ValueError("Noncanonical or duplicated decision field")
        item.verify(source)
        result.append(item)
    return tuple(result)
