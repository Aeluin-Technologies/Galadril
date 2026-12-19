"""Cache phrase embeddings once for the pinned upstream graph-kernel reference."""

import argparse
import asyncio
from pathlib import Path

from galadril_scribe.official_hipporag import triple
from galadril_scribe.retrieval_benchmarks import (
    LegacyTextEmbeddings as LocalEmbeddings,
)
from galadril_scribe.retrieval_contracts import EmbedTexts
from retrieval_benchmark import PhraseVectors, load_benchmark


class _Arguments(argparse.Namespace):
    output: Path
    cache: str


async def generate(output: Path, cache: str) -> None:
    """Write normalized phrase vectors in the benchmark's embedding space."""
    source = load_benchmark()
    normalized = {
        phrase
        for document in source.documents
        for fact in document.facts
        for subject, _, object_ in (triple(fact),)
        for phrase in (subject, object_)
    }
    if "" in normalized:
        raise ValueError("Empty normalized phrase identity")

    phrases = sorted(normalized)
    model = LocalEmbeddings(cache)
    vectors: dict[str, tuple[float, ...]] = {}
    for offset in range(0, len(phrases), 32):
        batch = tuple(phrases[offset : offset + 32])
        embedded = await model.embed(EmbedTexts(texts=batch, query=False))
        if embedded.profile_id != source.embedding_profile:
            raise ValueError("Phrase embedding profile changed")
        vectors.update(zip(batch, embedded.vectors, strict=True))
    result = PhraseVectors(profile_id=source.embedding_profile, vectors=vectors)
    output.write_text(result.model_dump_json() + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", required=True)
    arguments = _Arguments()
    parser.parse_args(namespace=arguments)
    asyncio.run(generate(arguments.output, arguments.cache))
