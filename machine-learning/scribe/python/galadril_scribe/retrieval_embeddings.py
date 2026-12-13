"""Produce one ephemeral evidence view in the pair of authorized encoder roles."""

from collections.abc import Mapping
from itertools import batched

from galadril_pipeline.embedding_profiles import EmbeddingProfile

from galadril_scribe.retrieval_contracts import (
    EmbeddedTexts,
    Embedder,
    EmbedTexts,
)


async def _execute(
    adapter: Embedder,
    profile: EmbeddingProfile,
    texts: tuple[str, ...],
    *,
    query: bool,
) -> EmbeddedTexts:
    role = profile.query if query else profile.index
    request = EmbedTexts(
        texts=texts, query=query, execution_id=role.execution_id
    )
    response = await adapter.embed(request)
    response.verify(request)
    if (
        response.encoder != role
        or len(response.vectors[0]) != profile.dimension
    ):
        raise ValueError("Graph embedding receipt mismatch")
    return response


async def graph_vectors(
    adapter: Embedder,
    profile: EmbeddingProfile,
    query_text: str,
    inputs: Mapping[str, str],
) -> tuple[EmbeddedTexts, dict[str, tuple[float, ...]]]:
    """Deduplicate text only within this authorized execution and discard it afterwards."""
    if profile.metric != "cosine" or any(
        "text" not in role.modalities for role in (profile.query, profile.index)
    ):
        raise ValueError("Incompatible graph profile")
    query = await _execute(adapter, profile, (query_text,), query=True)
    by_text: dict[str, tuple[float, ...]] = {}
    for texts in batched(dict.fromkeys(inputs.values()), 32):
        result = await _execute(adapter, profile, texts, query=False)
        by_text.update(zip(texts, result.vectors, strict=True))
    return query, {key: by_text[text] for key, text in inputs.items()}
