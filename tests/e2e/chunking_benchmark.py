"""Cached native embeddings compare boundaries and experimental causal pooling."""

import math
import statistics
from pathlib import Path
from typing import TypedDict

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat
from retrieval_benchmark import Benchmark, cosine, load_benchmark


class CachedChunk(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    text: str
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    vector: tuple[FiniteFloat, ...]


class ChunkingVariant(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    profile: str
    chunks: tuple[CachedChunk, ...]
    query_vectors: dict[str, tuple[FiniteFloat, ...]]


class ChunkingCache(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    source_sha256: str
    text: str
    evidence_spans: dict[str, tuple[int, int]]
    relevant: dict[str, tuple[str, ...]]
    variants: dict[str, ChunkingVariant]


class ChunkingReport(TypedDict):
    queries: int
    late_chunking_status: str
    source_evidence_recall_at_5: dict[str, float]
    chunk_counts: dict[str, int]


def load_chunking(
    path: Path | None = None, *, source: Benchmark | None = None
) -> ChunkingCache:
    """Validate a saved chunking cache against the supplied or default benchmark."""
    if path is None:
        path = Path(__file__).parent / "fixtures" / "retrieval_chunking.json"
    if source is None:
        source = load_benchmark()
    cache = ChunkingCache.model_validate_json(path.read_bytes())
    if cache.source_sha256 != source.source_sha256:
        raise ValueError("Chunking cache does not match the ESKG source")
    if cache.relevant != {query.id: query.relevant for query in source.queries}:
        raise ValueError("Chunking qrels differ from source evidence")
    if cache.evidence_spans.keys() != {
        document.id for document in source.documents
    }:
        raise ValueError("Chunking evidence identities changed")
    for document in source.documents:
        start, end = cache.evidence_spans[document.id]
        if (
            not 0 <= start < end <= len(cache.text)
            or cache.text[start:end] != document.text
        ):
            raise ValueError("Chunking evidence location changed")
    for variant in cache.variants.values():
        if variant.query_vectors.keys() != cache.relevant.keys():
            raise ValueError("Chunking query vectors differ from source qrels")
        if len(variant.chunks) < 6:
            raise ValueError("Recall@5 needs more than five chunk candidates")
        for chunk in variant.chunks:
            if (
                not 0 <= chunk.start < chunk.end <= len(cache.text)
                or chunk.text != cache.text[chunk.start : chunk.end]
            ):
                raise ValueError("Chunk source span changed")
        for vector in [
            *(chunk.vector for chunk in variant.chunks),
            *variant.query_vectors.values(),
        ]:
            if len(vector) != 1024 or not math.isclose(
                math.fsum(value * value for value in vector), 1, abs_tol=1e-5
            ):
                raise ValueError("Invalid cached chunk embedding")
    return cache


def chunking_report(data: ChunkingCache) -> ChunkingReport:
    """Count a source passage once when a top-five chunk covers at least half of it."""
    scores: dict[str, float] = {}
    for label, variant in data.variants.items():
        values: list[float] = []
        for query, relevant in data.relevant.items():
            ranked = sorted(
                variant.chunks,
                key=lambda chunk: (
                    -cosine(variant.query_vectors[query], chunk.vector),
                    chunk.start,
                ),
            )[:5]
            found = 0
            for identifier in relevant:
                start, end = data.evidence_spans[identifier]
                if any(
                    max(0, min(end, chunk.end) - max(start, chunk.start))
                    >= (end - start) / 2
                    for chunk in ranked
                ):
                    found += 1
            values.append(found / len(relevant))
        scores[label] = statistics.mean(values)
    return {
        "queries": len(data.relevant),
        "late_chunking_status": "experimental_causal_pooling_only",
        "source_evidence_recall_at_5": scores,
        "chunk_counts": {
            label: len(variant.chunks)
            for label, variant in data.variants.items()
        },
    }
