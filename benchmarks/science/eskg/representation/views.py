"""Shared input projections for isolated retrieval experiments."""

import re
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

_MIB = 1 << 20
Triple = tuple[str, str, str]
_STAMP = re.compile(
    r"([0-9]{4})/([0-9]{2})/([0-9]{2}) "
    r"\((?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\) ([0-9]{2}):([0-9]{2})"
)
_SENTENCE = re.compile(r"(?:\A|(?<=[.!?])(?=\s))[^.!?]+[.!?](?=\s|$)")
_CLAUSE = re.compile(
    r"I ((?:do not |did not )?(?:like|love|prefer|own|live in|work at|"
    r"visit|buy|have|use)|bought|visited|moved to|worked at|owned|had|"
    r"am not|was not|am|was) (.{1,256})[.!]"
)


class Time(Enum):
    """Fixed recording semantics, with no inference about validity."""

    RELEASE = "release"
    SORTED = "sorted"
    ASOF = "asof"


class Unit(Enum):
    """One unit of retrieval before session pooling."""

    SESSION = "session"
    HALF = "half"
    TURN = "turn"
    EXCHANGE = "exchange"


class _Strict(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, hide_input_in_errors=True
    )


class Turn(_Strict):
    """A speaker's source text with no grader annotations."""

    role: Literal["user", "assistant"]
    content: str = Field(repr=False)


class Session(_Strict):
    """An occurrence in submitted order, never keyed by its text."""

    stamp: str
    turns: tuple[Turn, ...] = Field(min_length=1, repr=False)


@dataclass(frozen=True, slots=True, repr=False)
class Anchor:
    """Extractive cue and exact Unicode extent within its source turn."""

    turn: int
    start: int
    end: int
    sentence: str
    triple: Triple


@dataclass(frozen=True, slots=True, repr=False)
class Piece:
    """A contiguous [first, end) turn range of one admitted session."""

    parent: int
    first: int
    end: int
    anchor_text: str
    anchors: tuple[Anchor, ...]
    overflow: int

    @property
    def text(self) -> str:
        """Return the common retrieval surface including extractive cues."""
        return " ".join((*[a.sentence for a in self.anchors], self.anchor_text))


@dataclass(frozen=True, slots=True, repr=False)
class View:
    """Private coordinator mapping. Only projected payloads go to retrieval."""

    origins: tuple[int, ...]
    pieces: tuple[Piece, ...]

    @property
    def texts(self) -> tuple[str, ...]:
        """Passages in admitted order, including repeated occurrences."""
        return tuple(p.text for p in self.pieces)

    @property
    def triples(self) -> tuple[tuple[Triple, ...], ...]:
        """Clause inventory aligned to passage positions."""
        return tuple(tuple(a.triple for a in p.anchors) for p in self.pieces)

    def pool(self, ranked: tuple[int, ...]) -> tuple[int, ...]:
        """Pool the entire supplied ranking by best child, without truncation."""
        if (
            len(ranked) > len(self.pieces)
            or any(
                type(i) is not int or i < 0 or i >= len(self.pieces)
                for i in ranked
            )
            or len(ranked) != len(set(ranked))
        ):
            raise ValueError("Invalid passage ordering")
        return tuple(dict.fromkeys(self.pieces[i].parent for i in ranked))


def timestamp(value: str) -> datetime:
    """Read an unzoned minute from a strict calendar stamp."""
    match = _STAMP.fullmatch(value)
    if match is None:
        raise ValueError("Unknown timestamp syntax")
    year, month, day, hour, minute = match.groups()
    return datetime(int(year), int(month), int(day), int(hour), int(minute))


def _admit(
    sessions: tuple[Session, ...], cut: datetime, time: Time
) -> tuple[int, ...]:
    rows: list[tuple[datetime, int]] = []
    for i, session in enumerate(sessions):
        stamp = timestamp(session.stamp)
        if time is Time.ASOF and stamp > cut:
            continue
        if stamp.date() > cut.date() or (
            rows and time is Time.RELEASE and rows[-1][0].date() > stamp.date()
        ):
            raise ValueError("Invalid calendar cut")
        if len(rows) >= 512:
            raise ValueError("Session capacity")
        rows.append((stamp, i))
    if time is not Time.RELEASE:
        rows.sort()
    return tuple(i for _, i in rows)


def _half(texts: tuple[str, ...]) -> int:
    total = sum(len(t) + 1 for t in texts)
    best = total
    index = 1
    consumed = 0
    for i, t in enumerate(texts[:-1], 1):
        consumed += len(t) + 1
        distance = abs(2 * consumed - total)
        if distance < best:
            best = distance
            index = i
    return index


def _ranges(
    unit: Unit, turns: tuple[Turn, ...], texts: tuple[str, ...]
) -> list[tuple[int, int]]:
    n = len(turns)
    if unit is Unit.SESSION or n == 1:
        return [(0, n)]
    if unit is Unit.HALF:
        pivot = _half(texts)
        return [(0, pivot), (pivot, n)]
    spans: list[tuple[int, int]] = []
    i = 0
    while i < n:
        end = i + 1
        if (
            unit is Unit.EXCHANGE
            and end < n
            and turns[i].role == "user"
            and turns[end].role == "assistant"
        ):
            end += 1
        spans.append((i, end))
        if len(spans) > 4096:
            raise ValueError("Passage capacity")
        i = end
    return spans


def _extract(
    turns: tuple[Turn, ...], first: int, end: int
) -> tuple[tuple[Anchor, ...], int]:
    anchors: list[Anchor] = []
    overflow = 0
    for i in range(first, end):
        if turns[i].role != "user":
            continue
        text = turns[i].content
        for match in _SENTENCE.finditer(text):
            raw = match.group()
            sentence = " ".join(raw.split())
            parsed = _CLAUSE.fullmatch(sentence)
            if parsed is None or not any(c.isalnum() for c in parsed[2]):
                continue
            if len(anchors) == 8:
                overflow += 1
                continue
            start = match.end() - len(raw.lstrip())
            anchors.append(
                Anchor(
                    i, start, match.end(), sentence, ("I", parsed[1], parsed[2])
                )
            )
    return tuple(anchors), overflow


def _normalize(turns: tuple[Turn, ...]) -> tuple[str, ...]:
    if len(turns) > _MIB or sum(len(t.content) for t in turns) > _MIB:
        raise ValueError("Session input limit")
    texts = tuple(" ".join(t.content.split()) for t in turns)
    if (
        any(not t for t in texts)
        or sum(len(t.encode()) + 1 for t in texts) - 1 > _MIB
    ):
        raise ValueError("Empty or oversized turn content")
    return texts


def project(
    sessions: tuple[Session, ...],
    question_date: str,
    *,
    time: Time = Time.RELEASE,
    unit: Unit = Unit.SESSION,
    enrich: bool = False,
) -> View:
    """Prepare complete candidates before any tokenizer, feature or score.

    Reject unknown modes, ambiguous dates, empty turns and excess input.
    The host must independently enforce model, wall, scratch and output caps.
    """
    if (
        not isinstance(time, Time)
        or not isinstance(unit, Unit)
        or type(enrich) is not bool
    ):
        raise ValueError("Unknown profile")
    origins = _admit(sessions, timestamp(question_date), time)
    pieces: list[Piece] = []
    used = 0
    for parent, source in enumerate(origins):
        turns = sessions[source].turns
        texts = _normalize(turns)
        for first, end in _ranges(unit, turns, texts):
            anchors: tuple[Anchor, ...] = ()
            overflow = 0
            if enrich:
                anchors, overflow = _extract(turns, first, end)
            piece = Piece(
                parent,
                first,
                end,
                " ".join(texts[first:end]),
                anchors,
                overflow,
            )
            size = len(piece.text.encode())
            used += size
            if size > _MIB or used > 16 * _MIB or len(pieces) >= 4096:
                raise ValueError("Representation capacity")
            pieces.append(piece)
    return View(origins, tuple(pieces))
