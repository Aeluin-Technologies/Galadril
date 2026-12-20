"""Cache local query embeddings and reranking once for a fixed, source-derived protocol."""

import argparse
import asyncio
import hashlib
from dataclasses import dataclass
from pathlib import Path

from galadril_scribe.retrieval_benchmarks import (
    LegacyTextEmbeddings as LocalEmbeddings,
)
from galadril_scribe.retrieval_benchmarks import LocalReranker
from galadril_scribe.retrieval_contracts import (
    EmbedTexts,
    FactCandidate,
    RecognizeFacts,
)
from galadril_scribe.retrieval_eru import anchored_indices
from official_memory import MemoryFixture, MemoryQuestion
from retrieval_benchmark import Benchmark, Document, cosine, load_benchmark


class _Arguments(argparse.Namespace):
    cache: Path
    output: Path


@dataclass(frozen=True, slots=True)
class _QuestionSpec:
    id: str
    text: str
    source_row: int
    relevant: tuple[str, ...]


def _question_specs(data: Benchmark) -> tuple[_QuestionSpec, ...]:
    groups: dict[int, dict[str, Document]] = {}
    for document in data.documents:
        group = groups.setdefault(document.customer_id, {})
        kind, _, _ = document.id.partition(":")
        if kind in group:
            raise ValueError(
                "Duplicate customer evidence in official memory fixture"
            )
        group[kind] = document

    questions: list[_QuestionSpec] = []
    for customer, group in sorted(groups.items()):
        if group.keys() != {"source-row", "invoice", "customer"}:
            raise ValueError(
                "Incomplete customer evidence in official memory fixture"
            )
        product, invoice, country = (
            group["source-row"],
            group["invoice"],
            group["customer"],
        )
        if not product.facts or not invoice.facts:
            raise ValueError(
                "Missing product or invoice facts in official memory fixture"
            )
        cases = (
            (
                f"Which country is connected to {product.facts[0].subject} through its invoice and customer?",
                (product.id, invoice.id, country.id),
            ),
            (
                f"Which product is linked to Customer {customer}, and on which invoice?",
                (product.id, invoice.id),
            ),
            (
                f"What was the transaction date of {invoice.facts[0].subject}, and which country does its customer trade with?",
                (invoice.id, country.id),
            ),
            (
                f"Which product is connected to {invoice.facts[0].subject}, and what is its unit price?",
                (product.id,),
            ),
        )
        questions.extend(
            _QuestionSpec(
                f"{product.source_row}:{number}",
                text,
                product.source_row,
                relevant,
            )
            for number, (text, relevant) in enumerate(cases)
        )
    return tuple(questions)


async def generate(cache: Path, output: Path) -> None:
    """Build the official question cache against the benchmark's source and profiles."""
    data = load_benchmark()
    specs = _question_specs(data)
    embedder = LocalEmbeddings(str(cache / "qwen"))
    reranker = LocalReranker(str(cache / "bge"))
    texts = tuple(document.text for document in data.documents)
    document_ids = tuple(document.id for document in data.documents)
    evidence = tuple(
        (
            hashlib.sha256(document.id.encode()).hexdigest(),
            ordinal,
            fact,
            data.vector(f"{fact.subject} {fact.predicate} {fact.object}"),
        )
        for document in data.documents
        for ordinal, fact in enumerate(document.facts)
    )
    questions: list[MemoryQuestion] = []
    for spec in specs:
        embedded = await embedder.embed(
            EmbedTexts(texts=(spec.text,), query=True)
        )
        if embedded.profile_id != data.embedding_profile:
            raise ValueError("Embedding model profile changed")
        (query_vector,) = embedded.vectors
        scores = await reranker.scores(spec.text, texts)
        if reranker.profile_id != data.reranker_profile:
            raise ValueError("Reranker model profile changed")
        request = RecognizeFacts(
            query=spec.text,
            facts=tuple(
                FactCandidate(
                    passage_id=passage_id,
                    ordinal=ordinal,
                    fact=fact,
                    similarity=cosine(query_vector, vector),
                )
                for passage_id, ordinal, fact, vector in evidence
            ),
        )
        recognized = tuple(
            request.facts[index].fact for index in anchored_indices(request)
        )
        questions.append(
            MemoryQuestion(
                id=spec.id,
                text=spec.text,
                source_row=spec.source_row,
                relevant=spec.relevant,
                query_vector=query_vector,
                reranking=dict(zip(document_ids, scores, strict=True)),
                recognized=recognized,
            )
        )
        print(
            f"Cached {len(questions)} / {len(specs)} local questions",
            flush=True,
        )

    fixture = MemoryFixture(
        source_sha256=data.source_sha256,
        embedding_profile=data.embedding_profile,
        reranker_profile=data.reranker_profile,
        recognition="local-eru:anchored_indices-v1",
        questions=tuple(questions),
    )
    output.write_text(fixture.model_dump_json() + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    arguments = _Arguments()
    parser.parse_args(namespace=arguments)
    asyncio.run(generate(arguments.cache, arguments.output))
