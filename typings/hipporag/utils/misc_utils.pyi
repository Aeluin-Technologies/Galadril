"""Consumed data shapes from HippoRAG 2.0.0a5."""

from dataclasses import dataclass, field
from typing import overload

import numpy as np

@dataclass
class NerRawOutput:
    chunk_id: str
    response: str | None
    unique_entities: list[str]
    metadata: dict[str, object]

@dataclass
class TripleRawOutput:
    chunk_id: str
    response: str | None
    triples: list[list[str]]
    metadata: dict[str, object]

@dataclass(frozen=True)
class Chunk:
    content: str
    source_id: str | None = None
    metadata: dict[str, object] = field(default_factory=dict)

@dataclass
class QuerySolution:
    question: str
    docs: list[str]
    doc_scores: (
        np.ndarray[tuple[int], np.dtype[np.float32 | np.float64]] | None
    ) = None
    answer: str | None = None
    gold_answers: list[str] | None = None
    gold_docs: list[str] | None = None
    thoughts: list[str] | None = None
    doc_metadata: list[dict[str, object]] | None = None
    graph_seeds: list[tuple[str, str, str]] | None = None

def compute_mdhash_id(content: str, prefix: str = "") -> str: ...
def extract_entity_nodes(
    chunk_triples: list[list[tuple[str, ...]]],
) -> tuple[list[str], list[list[str]]]: ...
@overload
def text_processing(text: str) -> str: ...
@overload
def text_processing(text: list[str]) -> list[str]: ...
