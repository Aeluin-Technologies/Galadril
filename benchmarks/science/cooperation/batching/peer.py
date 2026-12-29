"""A bounded transport for one arm of one public development run."""

from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from itertools import batched

from pydantic import TypeAdapter
from science.cooperation.linker import Prepared, prepare
from science.cooperation.projection import Projected
from science.registers.provider import Provider
from science.registers.triad_reader import Evidence, decode, link, requests

FRAME = TypeAdapter(Projected)


class Arm(StrEnum):
    """The five independent LI calls in the frozen development protocol."""

    AL = "AL"
    AGL = "AGL"
    AEL = "AEL"
    AGEL = "AGEL"
    CHALLENGE = "challengeL"


class Study:
    """Process-local scope for one public fixture, without access authority."""


@dataclass(frozen=True, slots=True)
class Panel:
    """One projection with its own independently checked GOL and ESKG cut."""

    study: Study
    source: str
    prepared: Prepared

    @classmethod
    def admit(cls, study: Study, data: Projected) -> "Panel":
        """Read both peers separately for this source before grouping."""
        return cls(
            study, sha256(FRAME.dump_json(data)).hexdigest(), prepare(data)
        )


@dataclass(frozen=True, slots=True)
class Delivery:
    """Original framed proof bytes and summaries for one complete panel."""

    source: str
    arm: Arm
    wire: bytes
    evidence: tuple[Evidence, ...]


def collect(
    study: Study, arm: Arm, panels: tuple[Panel, ...], model: Provider
) -> tuple[Delivery, ...]:
    """Group one through ten nonoverlapping panels and reject any partial result.

    Every group is a single attempt. The caller must discard its whole
    output on an error and retain the original failure.
    """
    if (
        not 1 <= len(panels) <= 10
        or any(panel.study is not study for panel in panels)
        or len({panel.source for panel in panels}) != len(panels)
    ):
        raise ValueError("Invalid transfer scope")
    rosters = tuple(panel.prepared.rosters[arm.value[:-1]] for panel in panels)
    if any(len(rows) != 24 for rows in rosters):
        raise ValueError("Incomplete panel")
    rows = tuple(row for roster in rosters for row in roster)
    items = requests(rows, model)
    result = link(items, rows)

    # Locate boundaries only in an already verified stream. Replaying
    # every slice through the owning decoder rejects ambiguous boundaries,
    # including a stray header prefix inside a binary payload.
    groups = tuple(batched(items, 24, strict=True))
    offsets = [0]
    for group in groups[1:]:
        marker = group[0].prefix() + b"\t"
        offsets.append(result.wire.index(marker, offsets[-1] + 1))
    offsets.append(len(result.wire))
    deliveries: list[Delivery] = []
    for panel, group, start, end in zip(
        panels, groups, offsets[:-1], offsets[1:], strict=True
    ):
        wire = result.wire[start:end]
        deliveries.append(
            Delivery(panel.source, arm, wire, decode(group, wire))
        )
    if (
        tuple(item for delivery in deliveries for item in delivery.evidence)
        != result.evidence
    ):
        raise ValueError("Mismatched transfer summaries")
    return tuple(deliveries)
