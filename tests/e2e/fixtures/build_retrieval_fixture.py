"""Generate expensive model outputs once; normal tests never load model weights."""

import argparse
import asyncio
import csv
import hashlib
import io
import sys
from pathlib import Path

from galadril_scribe.retrieval import Fact
from galadril_scribe.retrieval_benchmarks import (
    LegacyTextEmbeddings as LocalEmbeddings,
)
from galadril_scribe.retrieval_benchmarks import LocalReranker
from galadril_scribe.retrieval_contracts import EmbedTexts
from pydantic import BaseModel, ConfigDict

# The documented direct script invocation must also find the sibling E2E package.
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from retrieval_benchmark import (
    Benchmark,
    Document,
    Query,
    RecognitionCache,
    Recognized,
)


class _RetailRow(BaseModel):
    """Keep the original CSV spellings used in source-linked evidence."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True, strict=True
    )

    source_row: str
    customer_id: str
    invoice_no: str
    stock_code: str
    description: str
    quantity: str
    invoice_date: str
    unit_price: str
    country: str


class _Arguments(argparse.Namespace):
    cache: str


def _corpus(source: bytes) -> tuple[tuple[Document, ...], tuple[Query, ...]]:
    """Select the first non-cancelled invoice for each of eight customers."""
    customers: set[str] = set()
    identifiers: set[str] = set()
    documents: list[Document] = []
    queries: list[Query] = []
    for fields in csv.DictReader(
        io.StringIO(source.decode("utf-8"), newline="")
    ):
        row = _RetailRow.model_validate(fields)
        customer, invoice, product = (
            row.customer_id,
            row.invoice_no,
            row.stock_code,
        )
        if customer in customers or invoice.startswith("C"):
            continue
        customers.add(customer)

        line = f"source-row:{row.source_row}"
        ids = (line, f"invoice:{invoice}", f"customer:{customer}")
        if any(identifier in identifiers for identifier in ids):
            raise ValueError("Duplicate retrieval evidence ID")
        identifiers.update(ids)

        facts = (
            Fact(
                subject=f"Product {product}",
                predicate="appears on",
                object=f"Invoice {invoice}",
            ),
            Fact(
                subject=f"Invoice {invoice}",
                predicate="belongs to",
                object=f"Customer {customer}",
            ),
            Fact(
                subject=f"Customer {customer}",
                predicate="trades with",
                object=row.country,
            ),
        )
        texts = (
            f"Product {product}, {row.description}, appears on invoice {invoice}. Quantity: {row.quantity}. Unit price: {row.unit_price}. Source row {row.source_row}.",
            f"Invoice {invoice} belongs to customer {customer}. Transaction date: {row.invoice_date}.",
            f"Customer {customer} trades with {row.country}. This country is recorded in the original retail transaction.",
        )
        for identifier, text, fact in zip(ids, texts, facts, strict=True):
            documents.append(
                Document(
                    id=identifier,
                    text=text,
                    facts=(fact,),
                    customer_id=int(customer),
                    source_row=int(row.source_row),
                    invoice_date=row.invoice_date,
                )
            )
        queries.append(
            Query(
                id=line,
                text=f"Which country trades with the customer whose invoice includes product {product} ({row.description})?",
                relevant=ids,
            )
        )
        if len(queries) == 8:
            break
    if len(queries) < 6:
        raise ValueError("Retrieval fixture requires at least six customers")
    return tuple(documents), tuple(queries)


async def generate(cache: str) -> None:
    """Write cached model output tied to the exact CSV bytes used as evidence."""
    root = Path(__file__).parent
    source = (root / "retail.csv").read_bytes()
    documents, queries = _corpus(source)

    embedder = LocalEmbeddings(cache + "/qwen3")
    reranker = LocalReranker(cache + "/bge-reranker")
    vectors: dict[str, tuple[float, ...]] = {}
    profile = ""
    document_texts = [document.text for document in documents]
    evidence_texts = list(
        dict.fromkeys(
            document_texts
            + [
                f"{fact.subject} {fact.predicate} {fact.object}"
                for document in documents
                for fact in document.facts
            ]
        )
    )
    for query_mode, texts in (
        (False, evidence_texts),
        (True, [query.text for query in queries]),
    ):
        for offset in range(0, len(texts), 8):
            batch = texts[offset : offset + 8]
            result = await embedder.embed(
                EmbedTexts(texts=tuple(batch), query=query_mode)
            )
            if profile and profile != result.profile_id:
                raise ValueError("Embedding profile changed")
            profile = result.profile_id
            for text, vector in zip(batch, result.vectors, strict=True):
                key = hashlib.sha256(
                    f"{int(query_mode)}:{text}".encode()
                ).hexdigest()
                vectors[key] = tuple(round(value, 8) for value in vector)
            print("embedded", query_mode, offset + len(batch), flush=True)

    scores: dict[str, dict[str, float]] = {}
    passages = tuple(document_texts)
    for query in queries:
        ranks = await reranker.scores(query.text, passages)
        scores[query.id] = {
            document.id: score
            for document, score in zip(documents, ranks, strict=True)
        }
        print("reranked", query.id, flush=True)

    output = Benchmark(
        schema_version=1,
        source="https://archive.ics.uci.edu/dataset/352/online+retail",
        license="CC-BY-4.0",
        source_sha256=hashlib.sha256(source).hexdigest(),
        embedding_profile=profile,
        reranker_profile=reranker.profile_id,
        documents=documents,
        queries=queries,
        vectors=vectors,
        reranking=scores,
        rerankers={},
        recognition=RecognitionCache(
            model="local-eru:pending",
            queries={
                query.id: Recognized(prompt_sha256="0" * 64, facts=())
                for query in queries
            },
        ),
    )
    (root / "retrieval.json").write_text(
        output.model_dump_json(exclude_none=True) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", required=True)
    arguments = _Arguments()
    parser.parse_args(namespace=arguments)
    asyncio.run(generate(arguments.cache))
