"""Real public APIs exercise cached inference against the same ESKG observations."""

import asyncio
import hashlib
import json
import os
from collections.abc import Sequence
from pathlib import Path
from typing import TypedDict

import psycopg
from assertions import eventually, require_mapping, require_sequence
from clients import (
    POSTGRES_DSN,
    TENANT_ID,
    UPLOADER_ID,
    GatewayClient,
    authenticated_token,
)
from embedding_fixture import replay_profiles
from pengolo_library import execute_pengolo_mutation, upload_pengolo_file
from retrieval_benchmark import Benchmark, Document, recall_at


class _SearchSelection(TypedDict):
    query: str
    mode: str
    recall_at_5: float
    sources: list[str]
    graph_used: bool


async def _rows(
    cursor: psycopg.AsyncCursor[tuple[object, ...]],
) -> Sequence[tuple[object, ...]]:
    """Keep dynamic driver values opaque until the query-specific checks."""
    return await cursor.fetchall()


def _source_identity(
    entity: object,
    customer: object,
    row: object,
) -> tuple[tuple[int, int], str]:
    if not isinstance(entity, str) or not entity:
        raise AssertionError("Missing ESKG entity identity")
    if type(customer) is not int or type(row) is not int:
        raise AssertionError("ESKG customer and source row must be integers")
    return (customer, row), entity


def _count(value: object) -> int:
    if type(value) is not int or value < 0:
        raise AssertionError("ESKG counts must be non-negative integers")
    return value


async def read_eskg_snapshot() -> tuple[
    dict[tuple[int, int], str], tuple[int, int]
]:
    """Capture tenant-scoped source identities and storage counts for comparison."""
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN
    ) as connection:
        rows = await connection.execute(
            "SELECT entity_id::text,(state_value->>'source_field')::integer,(state_value->'scalar_evidence'->>'source_row')::integer FROM entity_states WHERE tenant_id=%s AND state_value->>'label'='retail-customer'",
            (TENANT_ID,),
        )
        identities: dict[tuple[int, int], str] = {}
        for entity, customer, row in await _rows(rows):
            key, resolved = _source_identity(entity, customer, row)
            previous = identities.get(key)
            assert previous is None or previous == resolved, (
                "Ambiguous ESKG source identity"
            )
            identities[key] = resolved
        counts = await connection.execute(
            "SELECT (SELECT count(*) FROM entity_states WHERE tenant_id=%s),(SELECT count(*) FROM entity_embeddings WHERE tenant_id=%s)",
            (TENANT_ID, TENANT_ID),
        )
        count: tuple[object, ...] | None = await counts.fetchone()
        if count is None:
            raise AssertionError("Missing ESKG snapshot")
        entity_count, embedding_count = count
        return identities, (_count(entity_count), _count(embedding_count))


async def _bind_document_evidence(
    data: Benchmark, sources: dict[str, str]
) -> dict[tuple[int, int], tuple[str, str]]:
    """Attach source-derived fixture documents to actual observations without inventing identity links."""
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN
    ) as connection:
        cursor = await connection.execute(
            "SELECT entity_id::text,event_id,(state_value->>'source_field')::integer,(state_value->'scalar_evidence'->>'source_row')::integer FROM entity_states WHERE tenant_id=%s AND state_value->>'label'='retail-customer'",
            (TENANT_ID,),
        )
        bindings: dict[tuple[int, int], tuple[str, str]] = {}
        for entity, event, customer, row in await _rows(cursor):
            key, entity_id = _source_identity(entity, customer, row)
            if not isinstance(event, str) or not event:
                raise AssertionError("Missing ESKG source event identity")
            value = (entity_id, event)
            assert key not in bindings or bindings[key] == value, (
                "Ambiguous source observation"
            )
            bindings[key] = value
        events: dict[str, list[dict[str, str]]] = {}
        for document in data.documents:
            _, event = bindings[(document.customer_id, document.source_row)]
            events.setdefault(event, []).append(
                {
                    "source_id": sources[document.id],
                    "checksum": hashlib.sha256(
                        document.text.encode()
                    ).hexdigest(),
                }
            )
        for event, references in events.items():
            updated = await connection.execute(
                "UPDATE eskg_events SET properties=jsonb_set(properties,'{document_evidence}',%s::jsonb) WHERE tenant_id=%s AND event_id=%s RETURNING event_id",
                (json.dumps(references), TENANT_ID, event),
            )
            assert len(await updated.fetchall()) == 1, "Missing source event"
    return bindings


async def _reference_reports(
    data: Benchmark,
    identities: dict[tuple[int, int], str],
    bindings: dict[tuple[int, int], tuple[str, str]],
) -> dict[str, object]:
    """Load the independent offline oracles when the live report needs them."""
    from chunking_benchmark import chunking_report, load_chunking
    from hotpot_benchmark import evaluate_hotpot, load_hotpot
    from official_memory import compare_memory, load_memory
    from upstream_retrieval import compare_upstream

    return {
        "upstream_graph_reference": compare_upstream(
            data, eskg_bindings=identities
        ),
        "official_memory": await asyncio.to_thread(
            compare_memory, data, load_memory()[1], bindings=bindings
        ),
        "chunking_reference": chunking_report(load_chunking()),
        "hotpotqa_distractor_reference": evaluate_hotpot(load_hotpot()),
    }


async def exercise_retrieval(gateway: GatewayClient, data: Benchmark) -> None:
    """Compare retrieval modes while preserving the original ESKG observations."""
    preferred, _ = replay_profiles()
    identities, before = await read_eskg_snapshot()
    required_sources = {
        (document.customer_id, document.source_row)
        for document in data.documents
    }
    missing_sources = required_sources - identities.keys()
    assert not missing_sources, (
        f"Missing ingested ESKG sources: {sorted(missing_sources)}"
    )
    sources: dict[str, str] = {}
    documents_by_source: dict[str, Document] = {}
    for document in data.documents:
        file = await upload_pengolo_file(
            gateway,
            content=document.text.encode(),
            name=document.id.replace(":", "-") + ".txt",
        )
        identifier = file.get("id")
        assert isinstance(identifier, str) and identifier
        assert identifier not in documents_by_source, (
            "Duplicate uploaded source"
        )
        sources[document.id] = identifier
        documents_by_source[identifier] = document

    bindings = await _bind_document_evidence(data, sources)

    source_ids = list(sources.values())
    allowed_sources = set(source_ids)
    submitted = await gateway.execute(
        authenticated_token(UPLOADER_ID),
        "mutation($id:String!){indexDocument(id:$id)}",
        {"id": source_ids[0]},
    )
    assert submitted.get("indexDocument") is True

    async def indexed() -> bool | None:
        result = await gateway.execute(
            authenticated_token(UPLOADER_ID),
            "query { pengoloLibrary { items { id data { retrieval { status profileId } } } } }",
        )
        page = require_mapping(result.get("pengoloLibrary"), "library")
        ready: set[str] = set()
        for value in require_sequence(page.get("items"), "files"):
            file = require_mapping(value, "file")
            raw_metadata = require_mapping(file.get("data"), "metadata").get(
                "retrieval"
            )
            if raw_metadata is None:
                continue
            metadata = require_mapping(raw_metadata, "retrieval metadata")
            identifier = file.get("id")
            if (
                isinstance(identifier, str)
                and metadata.get("status") == "ready"
                and metadata.get("profileId") == preferred.space_id
            ):
                ready.add(identifier)
        return True if allowed_sources <= ready else None

    await eventually(
        indexed,
        timeout_seconds=240,
        description="shared retrieval corpus indexing",
    )
    totals = {
        mode: 0.0
        for mode in (
            "lexical",
            "semantic",
            "hybrid",
            "hipporag2",
            "hipporag2_eskg",
        )
    }
    selections: list[_SearchSelection] = []
    graph_queries = {"hipporag2": 0, "hipporag2_eskg": 0}
    for query in data.queries:
        relevant = {sources[identifier] for identifier in query.relevant}
        for mode in totals:
            result = await gateway.execute(
                authenticated_token(UPLOADER_ID),
                "query($input:DocumentSearchInput!){documentSearch(input:$input){hits{sourceId sourceChecksum unitId text similarity relevance graphScore eskgRefs{entityId eventId stateType}} warnings embeddingProfile rerankerProfile lexicalBackend engine}}",
                {
                    "input": {
                        "query": query.text,
                        "mode": "hipporag2"
                        if mode == "hipporag2_eskg"
                        else mode,
                        "includeEskg": mode == "hipporag2_eskg",
                        "limit": 5,
                        "fileIds": source_ids,
                    }
                },
            )
            page = require_mapping(result.get("documentSearch"), "search")
            assert page.get("lexicalBackend") == "bm25"
            dense_fallback = "graph_dense_fallback" in require_sequence(
                page.get("warnings"), "search warnings"
            )
            if mode.startswith("hipporag2"):
                assert page.get("engine") == "hipporag2-official", page
                graph_queries[mode] += int(not dense_fallback)
            if mode != "lexical":
                assert page.get("embeddingProfile") == preferred.space_id
            ranked: list[str] = []
            for value in require_sequence(page.get("hits"), "hits"):
                hit = require_mapping(value, "hit")
                identifier = hit.get("sourceId")
                assert (
                    isinstance(identifier, str)
                    and identifier in allowed_sources
                )
                ranked.append(identifier)
                if mode.startswith("hipporag2"):
                    assert (hit.get("graphScore") is None) == dense_fallback, (
                        page
                    )
                refs = require_sequence(hit.get("eskgRefs"), "ESKG references")
                if mode != "hipporag2_eskg":
                    assert not refs
                else:
                    assert refs, {
                        "failure": "Explicit source-linked ESKG evidence is missing",
                        "query_id": query.id,
                        "source_id": identifier,
                        "unit_id": hit.get("unitId"),
                        "source_checksum": hit.get("sourceChecksum"),
                        "warnings": page.get("warnings"),
                        "engine": page.get("engine"),
                    }
                    document = documents_by_source[identifier]
                    expected = bindings[
                        (document.customer_id, document.source_row)
                    ]
                    pairs: set[tuple[str, str]] = set()
                    for value in refs:
                        ref = require_mapping(value, "ESKG reference")
                        entity, event = ref.get("entityId"), ref.get("eventId")
                        assert isinstance(entity, str) and entity
                        assert isinstance(event, str) and event
                        pairs.add((entity, event))
                    assert expected in pairs, (
                        "Search hit is missing its source observation"
                    )
                    assert all(event == expected[1] for _, event in pairs), (
                        "Search hit cites an unrelated observation"
                    )
            score = recall_at(ranked, relevant, 5)
            totals[mode] += score
            selections.append(
                {
                    "query": query.id,
                    "mode": mode,
                    "recall_at_5": score,
                    "sources": ranked,
                    "graph_used": mode.startswith("hipporag2")
                    and not dense_fallback,
                }
            )
    assert all(count > 0 for count in graph_queries.values()), (
        "Both official modes must execute PPR on grounded query seeds"
    )
    report: dict[str, object] = {
        "corpus": data.source,
        "queries": len(data.queries),
        "documents": len(data.documents),
        "embedding_profile": preferred.space_id,
        "recorded_encoder_profile": data.embedding_profile,
        "reranker_profile": data.reranker_profile,
        "recognition_model": data.recognition.model,
        "recall_at_5": {
            mode: value / len(data.queries) for mode, value in totals.items()
        },
        "results": selections,
        "graph_queries": graph_queries,
        **await _reference_reports(data, identities, bindings),
    }
    print("Retrieval benchmark:", json.dumps(report["recall_at_5"]), flush=True)
    assert totals["hipporag2"] + 1e-9 >= totals["semantic"], (
        "Associative retrieval regressed against the fixed dense baseline"
    )
    outsider = await gateway.execute(
        authenticated_token("e2e-sales-reader"),
        "query($input:DocumentSearchInput!){documentSearch(input:$input){hits{sourceId}}}",
        {
            "input": {
                "query": data.queries[0].text,
                "mode": "hipporag2",
                "fileIds": source_ids,
            }
        },
    )
    assert (
        require_mapping(outsider.get("documentSearch"), "scoped search").get(
            "hits"
        )
        == []
    )
    assert (await read_eskg_snapshot()) == (identities, before), (
        "Document indexing polluted ESKG state or entity vectors"
    )
    output = os.environ.get("TEST_UNDECLARED_OUTPUTS_DIR")
    if output:
        (Path(output) / "retrieval-benchmark.json").write_text(
            json.dumps(report, indent=2) + "\n"
        )

    for identifier in source_ids:
        assert (
            await execute_pengolo_mutation(
                gateway, "deletePengoloFile", {"id": identifier}
            )
            is True
        )
