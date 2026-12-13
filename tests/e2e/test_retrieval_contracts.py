"""Fixture generation and ESKG evidence contracts for the retrieval scenario."""

import asyncio
import csv
import hashlib
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Never

import build_retrieval_fixture as fixture_builder
import pytest
import retrieval_lifecycle as lifecycle
from assertions import require_mapping, require_sequence
from clients import GatewayClient
from embedding_fixture import replay_profiles
from galadril_scribe.retrieval_contracts import EmbeddedTexts, EmbedTexts
from pydantic import JsonValue, TypeAdapter
from retrieval_benchmark import Benchmark, Document, Query, RecognitionCache

_RETAIL_FIELDS = (
    "source_row",
    "customer_id",
    "invoice_no",
    "stock_code",
    "description",
    "quantity",
    "invoice_date",
    "unit_price",
    "country",
)


def _retail_rows(root: Path, rows: list[tuple[int, int, str]]) -> Path:
    source = root / "retail.csv"
    with source.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(_RETAIL_FIELDS)
        for line, customer, invoice in rows:
            writer.writerow(
                (
                    line,
                    customer,
                    invoice,
                    f"P{line}",
                    "café",
                    2,
                    "2010-12-03T16:35:00",
                    "2.10",
                    "Belgium",
                )
            )
    return source


def _fixture_directory(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    monkeypatch.setattr(
        fixture_builder, "__file__", str(root / "build_retrieval_fixture.py")
    )


def test_generator_rejects_duplicate_evidence_before_inference(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _retail_rows(tmp_path, [(1, 21, "100"), (2, 22, "100")])
    _fixture_directory(monkeypatch, tmp_path)

    def unexpected_model(_cache: str) -> Never:
        pytest.fail(
            "Ambiguous invoice evidence must be rejected before inference"
        )

    monkeypatch.setattr(fixture_builder, "LocalEmbeddings", unexpected_model)
    with pytest.raises(ValueError, match="Duplicate retrieval evidence ID"):
        asyncio.run(fixture_builder.generate(str(tmp_path / "model-cache")))
    assert not (tmp_path / "retrieval.json").exists()


@pytest.mark.parametrize("source_replaced", [False, True])
def test_generator_preserves_cached_fixture_contract(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    source_replaced: bool,
) -> None:
    source = _retail_rows(
        tmp_path,
        [
            (1, 30, "C100"),
            (2, 31, "101"),
            (3, 31, "102"),
            *[(line, line + 40, str(100 + line)) for line in range(4, 12)],
        ],
    )
    _fixture_directory(monkeypatch, tmp_path)
    source_digest = hashlib.sha256(source.read_bytes()).hexdigest()
    requests: list[EmbedTexts] = []
    ranked_queries: list[str] = []

    class Embeddings:
        def __init__(self, _cache: str) -> None:
            pass

        async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
            if source_replaced and not requests:
                source.write_text(
                    "changed source during inference\n", encoding="utf-8"
                )
            requests.append(request)
            return EmbeddedTexts(
                profile_id="a" * 64,
                vectors=tuple((1.0, *([0.0] * 1023)) for _ in request.texts),
            )

    class Reranker:
        profile_id = "b" * 64

        def __init__(self, _cache: str) -> None:
            pass

        async def scores(
            self, query: str, passages: tuple[str, ...]
        ) -> tuple[float, ...]:
            ranked_queries.append(query)
            return tuple(float(index) for index in range(len(passages)))

    monkeypatch.setattr(fixture_builder, "LocalEmbeddings", Embeddings)
    monkeypatch.setattr(fixture_builder, "LocalReranker", Reranker)
    asyncio.run(fixture_builder.generate(str(tmp_path / "model-cache")))

    output = (tmp_path / "retrieval.json").read_bytes()
    data = Benchmark.model_validate_json(output)
    assert output.endswith(b"\n")
    assert "café".encode() in output
    assert data.source_sha256 == source_digest
    assert data.embedding_profile == "a" * 64
    assert data.reranker_profile == "b" * 64
    assert [query.id for query in data.queries] == [
        "source-row:2",
        *(f"source-row:{line}" for line in range(4, 11)),
    ]
    assert data.queries[0].relevant == (
        "source-row:2",
        "invoice:101",
        "customer:31",
    )
    assert len(data.documents) == 24
    assert [batch.query for batch in requests].count(True) == 1
    assert max(len(batch.texts) for batch in requests) == 8
    assert ranked_queries == [query.text for query in data.queries]
    assert all(
        len(scores) == len(data.documents) for scores in data.reranking.values()
    )
    assert data.vector(data.queries[0].text, query=True)[0] == 1.0
    assert data.recognition.queries[data.queries[0].id].facts == ()


@pytest.mark.parametrize(
    ("observations", "counts", "error"),
    [
        (
            [("fixture-entity", 21, 1), ("fixture-entity", 21, 1)],
            (2, 1),
            None,
        ),
        (
            [("fixture-entity", 21, 1)],
            (0.25, 1),
            "ESKG counts must be non-negative integers",
        ),
        (
            [("fixture-entity", 21, 1), ("another-entity", 21, 1)],
            (2, 1),
            "Ambiguous ESKG source identity",
        ),
    ],
)
def test_snapshot_requires_unambiguous_identity_and_integer_counts(
    monkeypatch: pytest.MonkeyPatch,
    observations: list[tuple[str, int, int]],
    counts: tuple[int | float, int],
    error: str | None,
) -> None:
    class Cursor:
        async def fetchall(self) -> list[tuple[str, int, int]]:
            return observations

        async def fetchone(self) -> tuple[int | float, int]:
            return counts

    class Connection:
        async def __aenter__(self) -> "Connection":
            return self

        async def __aexit__(self, *_: object) -> None:
            pass

        async def execute(
            self, query: str, parameters: tuple[str, ...]
        ) -> Cursor:
            assert parameters == (lifecycle.TENANT_ID,) * (
                2 if "count(*)" in query else 1
            )
            return Cursor()

    async def connect(_dsn: str) -> Connection:
        return Connection()

    monkeypatch.setattr(lifecycle.psycopg.AsyncConnection, "connect", connect)
    if error is not None:
        with pytest.raises(AssertionError, match=error):
            asyncio.run(lifecycle.read_eskg_snapshot())
    else:
        snapshot = asyncio.run(lifecycle.read_eskg_snapshot())
        assert snapshot == ({(21, 1): "fixture-entity"}, counts)


@pytest.mark.parametrize("wrong_event", [False, True])
def test_retrieval_lifecycle_binds_hits_to_the_uploaded_observations(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    wrong_event: bool,
) -> None:
    """Run each search mode and reject a hit grounded in a different observation."""
    preferred, _ = replay_profiles()
    groups = range(1, 7)
    queries = tuple(
        Query(
            id=f"query-{group}",
            text=f"Find source {group}",
            relevant=tuple(f"doc-{group}-{position}" for position in range(3)),
        )
        for group in groups
    )
    documents = tuple(
        Document(
            id=identifier,
            text=f"Evidence for {identifier}",
            facts=(),
            customer_id=group + 100,
            source_row=group,
            invoice_date="2010-12-03",
        )
        for group, query in zip(groups, queries, strict=True)
        for identifier in query.relevant
    )
    data = Benchmark(
        schema_version=1,
        source="fixture",
        license="CC-BY-4.0",
        source_sha256="0" * 64,
        embedding_profile="fixture-embedding",
        reranker_profile="fixture-reranker",
        documents=documents,
        queries=queries,
        vectors={},
        reranking={},
        recognition=RecognitionCache(model="fixture", queries={}),
        rerankers={},
    )
    tenant = lifecycle.TENANT_ID
    source_ids = [f"source-{document.id}" for document in documents]
    query_groups = {
        query.text: group for group, query in zip(groups, queries, strict=True)
    }
    uploaded: list[str] = []
    deleted: list[str] = []
    events: dict[str, list[dict[str, object]]] = {}
    search_modes: set[tuple[str, bool]] = set()
    json_value = TypeAdapter(JsonValue)

    class Cursor:
        def __init__(self, rows: list[tuple[object, ...]]) -> None:
            self._rows = rows

        async def fetchall(self) -> list[tuple[object, ...]]:
            return self._rows

        async def fetchone(self) -> tuple[object, ...]:
            (row,) = self._rows
            return row

    class Connection:
        async def __aenter__(self) -> "Connection":
            return self

        async def __aexit__(self, *_: object) -> None:
            pass

        async def execute(
            self, query: str, parameters: tuple[str, ...]
        ) -> Cursor:
            if "COUNT(" in query.upper():
                assert parameters == (tenant, tenant)
                return Cursor([(len(groups), len(documents))])
            if query.startswith("UPDATE eskg_events"):
                payload, owner, event = parameters
                assert owner == tenant
                events[event] = [
                    require_mapping(value, "source evidence")
                    for value in require_sequence(
                        json_value.validate_json(payload), "evidence list"
                    )
                ]
                return Cursor([(event,)])

            assert parameters == (tenant,)
            if "event_id," in query:
                return Cursor(
                    [
                        (
                            f"entity-{group}",
                            f"event-{group}",
                            group + 100,
                            group,
                        )
                        for group in groups
                    ]
                )
            return Cursor(
                [(f"entity-{group}", group + 100, group) for group in groups]
            )

    async def connect(_dsn: str) -> Connection:
        return Connection()

    class Gateway(GatewayClient):
        def __init__(self) -> None:
            pass

        async def execute(
            self,
            token: str,
            query: str,
            variables: Mapping[str, object] | None = None,
            *,
            trace_id: str | None = None,
        ) -> dict[str, object]:
            assert trace_id is None
            if "indexDocument" in query:
                assert token == "uploader" and variables == {
                    "id": source_ids[0]
                }
                return {"indexDocument": True}
            if "pengoloLibrary" in query:
                assert token == "uploader"
                return {
                    "pengoloLibrary": {
                        "items": [
                            {
                                "id": source,
                                "data": {
                                    "retrieval": {
                                        "status": "ready",
                                        "profileId": preferred.space_id,
                                    }
                                },
                            }
                            for source in source_ids
                        ]
                        + [{"id": "unrelated", "data": {}}]
                    }
                }

            assert "documentSearch" in query and variables is not None
            request = require_mapping(
                variables.get("input"), "search parameters"
            )
            assert request.get("fileIds") == source_ids
            if token == "outsider":
                return {"documentSearch": {"hits": []}}

            assert token == "uploader"
            mode, text = request.get("mode"), request.get("query")
            assert isinstance(mode, str) and isinstance(text, str)
            assert request.get("limit") == 5
            group = query_groups[text]
            use_eskg = request.get("includeEskg") is True
            search_modes.add((mode, use_eskg))
            fallback = group == 1 and mode == "hipporag2"
            hits = [
                {
                    "sourceId": f"source-doc-{group}-{position}",
                    "graphScore": None if fallback else 0.9,
                    "eskgRefs": [
                        {
                            "entityId": f"entity-{group}",
                            "eventId": "foreign-event"
                            if wrong_event
                            else f"event-{group}",
                        }
                    ]
                    if use_eskg
                    else [],
                }
                for position in range(3)
            ]
            return {
                "documentSearch": {
                    "lexicalBackend": "bm25",
                    "engine": "hipporag2-official",
                    "embeddingProfile": preferred.space_id,
                    "warnings": ["graph_dense_fallback"] if fallback else [],
                    "hits": hits,
                }
            }

    async def upload(
        _gateway: GatewayClient, *, content: bytes, name: str
    ) -> dict[str, object]:
        document = documents[len(uploaded)]
        assert content == document.text.encode()
        assert name == f"{document.id}.txt"
        identifier = f"source-{document.id}"
        uploaded.append(identifier)
        return {"id": identifier}

    async def mutation(
        _gateway: GatewayClient, name: str, arguments: Mapping[str, object]
    ) -> bool:
        assert name == "deletePengoloFile"
        identifier = arguments.get("id")
        assert isinstance(identifier, str)
        deleted.append(identifier)
        return True

    async def reports(
        _benchmark: Benchmark,
        identities: dict[tuple[int, int], str],
        bindings: dict[tuple[int, int], tuple[str, str]],
    ) -> dict[str, object]:
        assert len(identities) == len(bindings) == len(groups)
        assert all(
            entity == identities[key] for key, (entity, _) in bindings.items()
        )
        return {"fixture_reference": True}

    def token(user: str) -> str:
        if user == lifecycle.UPLOADER_ID:
            return "uploader"
        assert user == "e2e-sales-reader"
        return "outsider"

    monkeypatch.setattr(lifecycle.psycopg.AsyncConnection, "connect", connect)
    monkeypatch.setattr(lifecycle, "authenticated_token", token)
    monkeypatch.setattr(lifecycle, "upload_pengolo_file", upload)
    monkeypatch.setattr(lifecycle, "execute_pengolo_mutation", mutation)
    monkeypatch.setattr(lifecycle, "_reference_reports", reports)
    monkeypatch.setenv("TEST_UNDECLARED_OUTPUTS_DIR", str(tmp_path))

    if wrong_event:
        with pytest.raises(
            AssertionError, match="missing its source observation"
        ):
            asyncio.run(lifecycle.exercise_retrieval(Gateway(), data))
        assert ("hipporag2", True) in search_modes
        assert not deleted
        return

    asyncio.run(lifecycle.exercise_retrieval(Gateway(), data))
    assert uploaded == deleted == source_ids
    assert search_modes == {
        ("lexical", False),
        ("semantic", False),
        ("hybrid", False),
        ("hipporag2", False),
        ("hipporag2", True),
    }
    for group in groups:
        expected = documents[(group - 1) * 3 : group * 3]
        assert events[f"event-{group}"] == [
            {
                "source_id": f"source-{document.id}",
                "checksum": hashlib.sha256(document.text.encode()).hexdigest(),
            }
            for document in expected
        ]
    report = require_mapping(
        json_value.validate_json(
            (tmp_path / "retrieval-benchmark.json").read_bytes()
        ),
        "retrieval report",
    )
    assert report.get("fixture_reference") is True


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
