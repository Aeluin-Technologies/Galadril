"""Retrieval fixture builders exercise their provenance and model contracts offline."""

import asyncio
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

import build_chunking_fixture
import build_official_memory_fixture
import build_reranker_fixture
import pytest
from chunking_benchmark import load_chunking
from galadril_inference.common.types import PredictionRequest, PredictionResult
from galadril_scribe.retrieval_contracts import EmbeddedTexts, EmbedTexts
from official_memory import MemoryFixture, load_memory
from retrieval_benchmark import load_benchmark

_VECTOR = (1.0, *(0.0 for _ in range(1023)))


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        (
            {"source_sha256": "0" * 64},
            "Chunking cache does not match the ESKG source",
        ),
        ({"relevant": {}}, "Chunking qrels differ from source evidence"),
        ({"evidence_spans": {}}, "Chunking evidence identities changed"),
        ({"variants": {}}, "Chunking cache lacks the structural variant"),
    ],
)
def test_contextual_builder_rejects_invalid_cache_before_loading_model(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    updates: dict[str, object],
    message: str,
) -> None:
    stale = load_chunking().model_copy(update=updates)
    output = tmp_path / "retrieval_chunking.json"
    original = stale.model_dump_json()
    output.write_text(original)

    def unexpected_model() -> None:
        pytest.fail("A stale chunking cache must fail before loading a model")

    monkeypatch.setattr(
        build_chunking_fixture, "Qwen3EmbeddingModel", unexpected_model
    )

    with pytest.raises(ValueError, match=message):
        asyncio.run(
            build_chunking_fixture.generate(output, "unused", "contextual")
        )

    assert output.read_text() == original


def test_contextual_builder_maps_utf8_spans_and_retires_the_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = load_chunking()
    text = "é" + cache.text
    moved = cache.model_copy(
        update={
            "text": text,
            "evidence_spans": {
                key: (start + 1, end + 1)
                for key, (start, end) in cache.evidence_spans.items()
            },
            "variants": {
                key: variant.model_copy(
                    update={
                        "chunks": tuple(
                            chunk.model_copy(
                                update={
                                    "start": chunk.start + 1,
                                    "end": chunk.end + 1,
                                }
                            )
                            for chunk in variant.chunks
                        )
                    }
                )
                for key, variant in cache.variants.items()
            },
        }
    )
    output = tmp_path / "retrieval_chunking.json"
    output.write_text(moved.model_dump_json(), encoding="utf-8")
    structural = moved.variants["structural"]
    expected = tuple(
        (
            len(text[: part.start].encode()) + 1,
            len(text[: part.end].encode()) + 1,
        )
        for part in structural.chunks
    )
    requests: list[PredictionRequest] = []

    class ContextualModel:
        closed = False

        def load(self, model_cache: str, **options: object) -> None:
            assert model_cache == "unused"
            assert options["embedding_mode"] == "tokens"

        def token_byte_offsets(self, source: str) -> tuple[int, ...]:
            assert source == text
            return (0, *range(len(source.encode()) + 1))

        def predict(self, request: PredictionRequest) -> PredictionResult:
            requests.append(request)
            values: Mapping[str, object]
            if request.features["text"] == text:
                assert request.features["token_spans"] == expected
                values = {
                    "profile_id": "f" * 64,
                    "embeddings": (_VECTOR,) * len(expected),
                }
            else:
                values = {"embedding": _VECTOR}
            return PredictionResult(request.model_name, "test", values)

        def cleanup(self) -> None:
            self.closed = True

    model = ContextualModel()
    monkeypatch.setattr(
        build_chunking_fixture, "Qwen3EmbeddingModel", lambda: model
    )
    asyncio.run(build_chunking_fixture.generate(output, "unused", "contextual"))

    updated = load_chunking(output)
    variant = updated.variants["causal_contextual_mean"]
    assert variant.profile == "f" * 64
    assert variant.chunks == tuple(
        chunk.model_copy(update={"vector": _VECTOR})
        for chunk in structural.chunks
    )
    assert updated.variants["structural"] == structural
    assert len(requests) == 1 + len(updated.relevant)
    assert model.closed


def test_pooled_builder_reuses_the_recorded_query_space(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    benchmark = load_benchmark()

    class PooledModel:
        def __init__(self, path: str) -> None:
            assert path == "unused"

        async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
            assert not request.query
            return EmbeddedTexts(
                profile_id=benchmark.embedding_profile,
                vectors=(_VECTOR,) * len(request.texts),
            )

    monkeypatch.setattr(build_chunking_fixture, "LocalEmbeddings", PooledModel)
    output = tmp_path / "retrieval_chunking.json"
    asyncio.run(build_chunking_fixture.generate(output, "unused", "pooled"))

    result = load_chunking(output, source=benchmark)
    assert result.variants.keys() == {"fixed", "structural"}
    for variant in result.variants.values():
        assert variant.profile == benchmark.embedding_profile
        assert variant.query_vectors == {
            query.id: benchmark.vector(query.text, query=True)
            for query in benchmark.queries
        }


@pytest.mark.parametrize("backend", ["bge", "qwen"])
def test_reranker_builder_preserves_other_backends_and_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    backend: Literal["bge", "qwen"],
) -> None:
    root = Path(__file__).parent
    original = load_benchmark()
    for name in ("retail.csv", "retrieval.json"):
        (tmp_path / name).write_bytes((root / name).read_bytes())
    profile_id = "f" * 64

    class Reranker:
        def __init__(self, path: str, *, backend: str) -> None:
            assert path == f"unused/{backend}-reranker"

        @property
        def profile_id(self) -> str:
            return profile_id

        async def scores(
            self, query: str, documents: tuple[str, ...]
        ) -> tuple[float, ...]:
            assert query in {item.text for item in original.queries}
            assert documents == tuple(item.text for item in original.documents)
            return tuple(float(index) for index in range(len(documents)))

    monkeypatch.setattr(build_reranker_fixture, "LocalReranker", Reranker)
    asyncio.run(
        build_reranker_fixture.generate("unused", backend, root=tmp_path)
    )

    result = load_benchmark(root=tmp_path)
    assert result.documents == original.documents
    assert result.queries == original.queries
    assert result.source_sha256 == original.source_sha256
    other = "qwen" if backend == "bge" else "bge"
    assert result.rerankers[other] == original.rerankers[other]
    updated = result.rerankers[backend]
    assert updated.profile == profile_id
    assert len(updated.seconds_per_query) == len(original.queries)
    assert updated.scores == {
        query.id: {
            item.id: float(index)
            for index, item in enumerate(original.documents)
        }
        for query in original.queries
    }
    legacy = updated if backend == "bge" else original.rerankers["bge"]
    assert (result.reranker_profile, result.reranking) == (
        legacy.profile,
        legacy.scores,
    )


def test_official_memory_builder_retains_questions_and_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    benchmark, original = load_memory()
    questions = {question.text: question for question in original.questions}
    document_ids = tuple(document.id for document in benchmark.documents)
    document_texts = tuple(document.text for document in benchmark.documents)

    class Embeddings:
        def __init__(self, path: str) -> None:
            assert path == str(tmp_path / "qwen")

        async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
            assert request.query
            (text,) = request.texts
            return EmbeddedTexts(
                profile_id=original.embedding_profile,
                vectors=(questions[text].query_vector,),
            )

    class Reranker:
        def __init__(self, path: str) -> None:
            assert path == str(tmp_path / "bge")
            self.profile_id = original.reranker_profile

        async def scores(
            self, query: str, documents: tuple[str, ...]
        ) -> tuple[float, ...]:
            assert documents == document_texts
            return tuple(
                questions[query].reranking[key] for key in document_ids
            )

    monkeypatch.setattr(
        build_official_memory_fixture, "LocalEmbeddings", Embeddings
    )
    monkeypatch.setattr(
        build_official_memory_fixture, "LocalReranker", Reranker
    )
    output = tmp_path / "retrieval_official.json"
    asyncio.run(build_official_memory_fixture.generate(tmp_path, output))

    assert MemoryFixture.model_validate_json(output.read_bytes()) == original


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))
