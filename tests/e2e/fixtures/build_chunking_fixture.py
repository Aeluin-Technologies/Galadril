"""Regenerate bounded native chunking measurements; never run during ordinary tests."""

import argparse
import asyncio
import bisect
from pathlib import Path
from typing import Literal

from chunking_benchmark import (
    CachedChunk,
    ChunkingCache,
    ChunkingVariant,
    load_chunking,
)
from galadril_inference.common.types import PredictionRequest
from galadril_inference.models.embedding.qwen3 import Qwen3EmbeddingModel
from galadril_scribe.retrieval import structural_chunks
from galadril_scribe.retrieval_benchmarks import (
    LegacyTextEmbeddings as LocalEmbeddings,
)
from galadril_scribe.retrieval_contracts import EmbedTexts
from pydantic import BaseModel, ConfigDict, FiniteFloat
from retrieval_benchmark import Benchmark, load_benchmark


class _Arguments(argparse.Namespace):
    output: Path
    cache: str
    stage: Literal["pooled", "contextual"]


class SpanOutput(BaseModel):
    model_config = ConfigDict(extra="ignore")
    profile_id: str
    embeddings: tuple[tuple[FiniteFloat, ...], ...]


class QueryOutput(BaseModel):
    model_config = ConfigDict(extra="ignore")
    embedding: tuple[FiniteFloat, ...]


async def _pooled_cache(source: Benchmark, model_cache: str) -> ChunkingCache:
    text = ""
    spans: dict[str, tuple[int, int]] = {}
    for document in source.documents:
        start = len(text)
        text += document.text
        spans[document.id] = (start, len(text))
        text += "\n\n"
    boundaries = {
        "fixed": [
            (start, min(start + 256, len(text)))
            for start in range(0, len(text), 224)
        ],
        "structural": [
            (part.start, part.end)
            for part in structural_chunks(text, max_characters=256, overlap=32)
        ],
    }
    embedder = LocalEmbeddings(model_cache)
    variants: dict[str, ChunkingVariant] = {}
    query_vectors = {
        query.id: source.vector(query.text, True) for query in source.queries
    }
    for label, parts in boundaries.items():
        embedded = await embedder.embed(
            EmbedTexts(
                texts=tuple(text[start:end] for start, end in parts),
                query=False,
            )
        )
        if embedded.profile_id != source.embedding_profile:
            raise ValueError("Chunk embedding model profile changed")
        variants[label] = ChunkingVariant(
            profile=embedded.profile_id,
            chunks=tuple(
                CachedChunk(
                    text=text[start:end],
                    start=start,
                    end=end,
                    vector=vector,
                )
                for (start, end), vector in zip(
                    parts, embedded.vectors, strict=True
                )
            ),
            query_vectors=query_vectors,
        )
    return ChunkingCache(
        source_sha256=source.source_sha256,
        text=text,
        evidence_spans=spans,
        relevant={query.id: query.relevant for query in source.queries},
        variants=variants,
    )


def _token_spans(
    text: str, chunks: tuple[CachedChunk, ...], offsets: tuple[int, ...]
) -> tuple[tuple[int, int], ...]:
    spans: list[tuple[int, int]] = []
    token_count = len(offsets) - 1
    for chunk in chunks:
        start = len(text[: chunk.start].encode("utf-8"))
        end = len(text[: chunk.end].encode("utf-8"))
        spans.append(
            (
                max(0, bisect.bisect_right(offsets, start) - 1),
                min(token_count, bisect.bisect_left(offsets, end)),
            )
        )
    return tuple(spans)


def _contextual_variant(
    data: ChunkingCache,
    source: Benchmark,
    contextual_parts: tuple[CachedChunk, ...],
    model: Qwen3EmbeddingModel,
) -> ChunkingVariant:
    offsets = model.token_byte_offsets(data.text)
    contextual_output = SpanOutput.model_validate(
        model.predict(
            PredictionRequest(
                model_name="qwen_embedding",
                features={
                    "text": data.text,
                    "token_spans": _token_spans(
                        data.text, contextual_parts, offsets
                    ),
                    "dimensions": 1024,
                },
            )
        ).prediction
    )
    queries = {
        query.id: QueryOutput.model_validate(
            model.predict(
                PredictionRequest(
                    model_name="qwen_embedding",
                    features={"text": query.text, "dimensions": 1024},
                )
            ).prediction
        ).embedding
        for query in source.queries
    }
    return ChunkingVariant(
        profile=contextual_output.profile_id,
        chunks=tuple(
            chunk.model_copy(update={"vector": vector})
            for chunk, vector in zip(
                contextual_parts, contextual_output.embeddings, strict=True
            )
        ),
        query_vectors=queries,
    )


def _contextual_cache(
    data: ChunkingCache, source: Benchmark, model_cache: str
) -> ChunkingCache:
    structural = data.variants.get("structural")
    if structural is None:
        raise ValueError("Chunking cache lacks the structural variant")
    model = Qwen3EmbeddingModel()
    model.load(
        model_cache,
        model_tier="0.6b",
        compute_type="q8_0",
        n_gpu_layers=0,
        n_ctx=8192,
        embedding_mode="tokens",
    )
    try:
        variant = _contextual_variant(data, source, structural.chunks, model)
    finally:
        model.cleanup()
    return data.model_copy(
        update={
            "variants": {**data.variants, "causal_contextual_mean": variant}
        }
    )


async def generate(
    output: Path, model_cache: str, stage: Literal["pooled", "contextual"]
) -> None:
    """Write one measurement stage and verify any saved inputs before inference."""
    source = load_benchmark()
    if stage == "pooled":
        data = await _pooled_cache(source, model_cache)
    else:
        saved = load_chunking(output, source=source)
        data = await asyncio.to_thread(
            _contextual_cache, saved, source, model_cache
        )
    output.write_text(data.model_dump_json() + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", required=True)
    parser.add_argument(
        "--stage", choices=("pooled", "contextual"), required=True
    )
    arguments = _Arguments()
    parser.parse_args(namespace=arguments)
    asyncio.run(generate(arguments.output, arguments.cache, arguments.stage))
