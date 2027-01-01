"""Bounded document projections never promote extracted relationships into ESKG facts."""

from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field, StrictFloat


class Fact(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    subject: str = Field(min_length=1, max_length=256)
    predicate: str = Field(min_length=1, max_length=256)
    object: str = Field(min_length=1, max_length=256)


class Passage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=16384)
    dense_score: StrictFloat = Field(
        default=0.0, ge=-1, le=1, allow_inf_nan=False
    )
    visual: bool = False
    facts: tuple[Fact, ...] = Field(default=(), max_length=8)


class OccurrenceLink(Protocol):
    """Authorized endpoints shared by the wire contract and the graph adapter."""

    @property
    def passage_id(self) -> str: ...

    @property
    def entity_id(self) -> str: ...

    @property
    def event_id(self) -> str: ...


def validate_graph_occurrences(
    passages: tuple[Passage, ...], links: tuple[OccurrenceLink, ...]
) -> None:
    """Require lossless sharing of a text-keyed chunk inside one authorized view.

    Each passage ID pins a source occurrence. The upstream index shares one
    chunk and score across equal texts, so its facts and ESKG endpoints must
    already agree for every occurrence. Keep revision IDs out of encoder input.
    """
    endpoints: dict[str, set[tuple[str, str]]] = {}
    for link in links:
        endpoints.setdefault(link.passage_id, set()).add(
            (link.event_id, link.entity_id)
        )

    originals: dict[str, Passage] = {}
    for passage in passages:
        original = originals.setdefault(passage.text, passage)
        if original.id != passage.id and (
            endpoints.get(original.id) != endpoints.get(passage.id)
            or frozenset(original.facts) != frozenset(passage.facts)
        ):
            raise ValueError("Ambiguous graph occurrence")


@dataclass(frozen=True, slots=True)
class Chunk:
    text: str
    start: int
    end: int


def _record_chunks(text: str, limit: int, overlap: int) -> list[Chunk] | None:
    """Pack bounded object lines once. Apply overlap only inside oversized rows.

    A privacy mask may consume the end of one line. An opening object key
    suffices for segmentation, never for validating the record or its receipt.
    """
    if not text.lstrip().startswith('{"') or "\n" not in text:
        return None
    chunks: list[Chunk] = []
    start = cursor = 0
    while cursor < len(text):
        boundary = text.find("\n", cursor)
        end = len(text) if boundary < 0 else boundary + 1
        if not text[cursor:end].lstrip().startswith('{"'):
            return None
        if end - start > limit and start < cursor:
            chunks.append(Chunk(text[start:cursor], start, cursor))
            start = cursor
        if end - cursor > limit:
            for part in _windows(text[cursor:end], limit, overlap):
                chunks.append(
                    Chunk(part.text, cursor + part.start, cursor + part.end)
                )
            start = end
        if len(chunks) > 2048:
            raise ValueError("Document chunk count exceeded")
        cursor = end
    if start < len(text):
        chunks.append(Chunk(text[start:], start, len(text)))
    if len(chunks) > 2048:
        raise ValueError("Document chunk count exceeded")
    return chunks


def structural_chunks(
    text: str, *, max_characters: int = 2048, overlap: int = 256
) -> list[Chunk]:
    """Preserve source spans while preferring paragraph and line boundaries."""
    if (
        len(text.encode()) > 1048576
        or not 128 <= max_characters <= 8192
        or not 0 <= overlap < max_characters // 2
    ):
        raise ValueError("Document chunking budget exceeded")
    if len(text) > max_characters:
        records = _record_chunks(text, max_characters, overlap)
        if records is not None:
            return records
    return _windows(text, max_characters, overlap)


def _windows(text: str, max_characters: int, overlap: int) -> list[Chunk]:
    chunks: list[Chunk] = []
    start = 0
    while start < len(text):
        end = min(start + max_characters, len(text))
        if end < len(text):
            floor = start + max_characters // 2
            for separator in ("\n\n", "\n", ". ", " "):
                boundary = text.rfind(separator, floor, end)
                if boundary >= floor:
                    end = boundary + len(separator)
                    break
        part = text[start:end]
        if part.strip():
            chunks.append(Chunk(part, start, end))
        if len(chunks) > 2048:
            raise ValueError("Document chunk count exceeded")
        if end == len(text):
            break
        start = max(start + 1, end - overlap)
    return chunks


def fuse_ranks(
    branches: list[list[str]], *, constant: int = 60
) -> list[tuple[str, float]]:
    """Rank fusion avoids interpreting BM25 and cosine as calibrated probabilities."""
    scores: dict[str, float] = {}
    if not 1 <= constant <= 256 or len(branches) > 4:
        raise ValueError("Fusion budget exceeded")
    for branch in branches:
        if len(branch) > 256:
            raise ValueError("Candidate budget exceeded")
        seen: set[str] = set()
        for rank, identifier in enumerate(branch, 1):
            if identifier not in seen:
                scores[identifier] = scores.get(identifier, 0.0) + 1 / (
                    constant + rank
                )
                seen.add(identifier)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))
