"""Ground candidate readings in immutable page text before procedural review."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date
from typing import Literal

type Kind = Literal[
    "court",
    "reference",
    "party",
    "filing",
    "notification",
    "event",
    "possible_deadline",
    "exhibit",
    "ground",
    "claim",
    "decision",
    "fact",
]
type Stance = Literal[
    "alleged",
    "disputed",
    "documented",
    "corroborated",
    "inferred",
    "judicial_finding",
]

# Match the beginning of a line only. A keyword inside a quotation or a
# reference to an exhibit in the body cannot classify the entire paragraph.
_HEADINGS: tuple[tuple[Kind, str], ...] = (
    ("court", r"tribunal|cour|conseil d['’]état"),
    ("reference", r"n[°º]|numéro|rg|rôle"),
    (
        "party",
        r"requérant(?:e|s|es)?|défendeur|défenderesse|demandeur|demanderesse|appelant|intimé",
    ),
    (
        "filing",
        r"requête|mémoire|assignation|plainte|acte|conclusions en défense",
    ),
    ("notification", r"notification|signification|accusé de réception"),
    ("event", r"audience|dépôt|communication|clôture"),
    ("possible_deadline", r"délai|échéance|date limite"),
    ("exhibit", r"pièce|annexe"),
    ("ground", r"moyen|motif|argument"),
    ("claim", r"conclusions|prétention|demande"),
    ("decision", r"décision|jugement|ordonnance|arrêt"),
    ("fact", r"fait|allégation"),
)
_PATTERNS: tuple[tuple[Kind, re.Pattern[str]], ...] = tuple(
    (kind, re.compile(rf"(?:{heading})(?=[\s:0-9]|$)", re.IGNORECASE))
    for kind, heading in _HEADINGS
)
_DATE = re.compile(
    r"(?<!\w)(?:[0-9]{2}/[0-9]{2}/[0-9]{4}|[0-9]{4}-[0-9]{2}-[0-9]{2})(?!\w)"
)


@dataclass(frozen=True, slots=True, repr=False)
class Reading:
    """One suggested classification. The passage remains the only quotation."""

    kind: Kind
    passage: str
    start_offset: int
    topic: str | None = None
    stance: Stance | None = None

    @property
    def end_offset(self) -> int:
        """Return the half-open end in Unicode scalar offsets."""
        return self.start_offset + len(self.passage)

    def verify(self, text: str) -> None:
        """Reject a fabricated passage, unanchored topic or ambiguous position."""
        if (
            not self.passage.strip()
            or len(self.passage) > 2048
            or self.start_offset < 0
            or text[self.start_offset : self.end_offset] != self.passage
        ):
            raise ValueError("Invalid source passage")
        if (self.topic is None) != (self.stance is None):
            raise ValueError("A position requires a topic and a stance")
        if self.topic is not None and (
            not self.topic.strip() or self.topic not in self.passage
        ):
            raise ValueError("Missing discussion topic")

    def observed_date(self) -> date | None:
        """Index one explicit calendar date without interpreting any time limit."""
        matches = [match.group() for match in _DATE.finditer(self.passage)]
        if len(matches) != 1:
            return None
        value = matches[0]
        if "/" in value:
            value = "-".join(reversed(value.split("/")))
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None


@dataclass(frozen=True, slots=True, repr=False)
class Page:
    """One previously admitted text projection. Its digest is over exact UTF-8."""

    text: str
    digest: str

    def __post_init__(self) -> None:
        if (
            not self.text.strip()
            or hashlib.sha256(self.text.encode()).hexdigest() != self.digest
        ):
            raise ValueError("Source page mismatch")

    def readings(self, annotations: tuple[Reading, ...]) -> tuple[Reading, ...]:
        """Retain contradictory readings, deduplicating only identical claims."""
        unique: dict[Reading, None] = {}
        for reading in annotations:
            reading.verify(self.text)
            unique[reading] = None
        offset = 0
        for line in self.text.splitlines(keepends=True):
            passage = line.strip()
            for kind, pattern in _PATTERNS:
                if pattern.match(passage):
                    reading = Reading(
                        kind, passage, offset + line.index(passage)
                    )
                    reading.verify(self.text)
                    unique[reading] = None
                    if len(unique) > 64:
                        raise ValueError("Review budget exceeded")
                    break
            offset += len(line)
        return tuple(sorted(unique, key=lambda item: item.start_offset))


@dataclass(frozen=True, slots=True)
class Conflict:
    """Positions to compare for the same literal topic, with no credibility ranking."""

    topic: str
    support: tuple[int, ...]
    dispute: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Review:
    """Page-local triage using indices into the ordered candidate list."""

    chronology: tuple[int, ...]
    undated: tuple[int, ...]
    conflicts: tuple[Conflict, ...]
    missing: tuple[str, ...]


def compare(readings: tuple[Reading, ...]) -> Review:
    """Group opposing positions and list headings absent from this projection."""
    dated: list[tuple[date, int]] = []
    undated: list[int] = []
    support: dict[str, list[int]] = {}
    dispute: dict[str, list[int]] = {}
    for index, reading in enumerate(readings):
        if (observed := reading.observed_date()) is not None:
            dated.append((observed, index))
        else:
            undated.append(index)
        if reading.topic is not None:
            positions = dispute if reading.stance == "disputed" else support
            positions.setdefault(reading.topic, []).append(index)
    expected = ("court", "reference", "party", "filing", "exhibit")
    present = {reading.kind for reading in readings}
    return Review(
        chronology=tuple(index for _, index in sorted(dated)),
        undated=tuple(undated),
        conflicts=tuple(
            Conflict(topic, tuple(positions), tuple(dispute[topic]))
            for topic, positions in support.items()
            if topic in dispute
        ),
        missing=tuple(kind for kind in expected if kind not in present),
    )
