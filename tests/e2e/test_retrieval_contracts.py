"""Fixture generation and ESKG evidence contracts for the retrieval scenario."""

import asyncio
import csv
import hashlib
import sys
from pathlib import Path
from typing import Never

import build_retrieval_fixture as fixture_builder
import pytest
import retrieval_lifecycle as lifecycle
from galadril_scribe.retrieval_contracts import EmbeddedTexts, EmbedTexts
from retrieval_benchmark import Benchmark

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


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
