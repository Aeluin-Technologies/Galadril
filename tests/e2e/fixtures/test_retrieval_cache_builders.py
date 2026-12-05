"""Offline builders preserve their source, model and checkpoint identities."""

import asyncio
import hashlib
import json
import sys
from pathlib import Path

import build_eru_fixture
import build_hotpot_fixture
import build_phrase_fixture
import pytest
from eru.documents import Projection
from galadril_scribe.retrieval import Fact
from galadril_scribe.retrieval_contracts import (
    EmbeddedTexts,
    EmbedTexts,
    RecognizedFacts,
    RecognizeFacts,
)
from galadril_scribe.retrieval_eru import recognition_prompt
from hotpot_benchmark import HotpotCache, load_hotpot, vector_key
from retrieval_benchmark import Benchmark, PhraseVectors, load_benchmark

_PROFILE = "f" * 64
_VECTOR = (1.0, *(0.0 for _ in range(1023)))


def test_hotpot_rerank_checks_the_supplied_source_before_model_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = load_hotpot()
    source = tmp_path / "source.json"
    source.write_text("[]", encoding="utf-8")
    output = tmp_path / "hotpotqa.json"
    original = cache.model_dump_json()
    output.write_text(original, encoding="utf-8")

    def unexpected_model(*_args: object, **_kwargs: object) -> None:
        pytest.fail(
            "A changed HotpotQA source must be rejected before model access"
        )

    monkeypatch.setattr(build_hotpot_fixture, "LocalReranker", unexpected_model)
    with pytest.raises(ValueError, match="Cached HotpotQA source changed"):
        asyncio.run(
            build_hotpot_fixture.generate(source, output, "unused", "rerank")
        )

    assert output.read_text(encoding="utf-8") == original


def test_eru_rejects_another_source_checkpoint_before_model_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    benchmark = load_benchmark()
    output = tmp_path / "retrieval.json"
    original = benchmark.model_dump_json()
    output.write_text(original, encoding="utf-8")
    checkpoint = tmp_path / "eru-progress-v3.json"
    checkpoint.write_text(
        '{"source_sha256":"' + "0" * 64 + '","profile_id":"' + "f" * 64 + '"}',
        encoding="utf-8",
    )
    monkeypatch.setattr(
        build_eru_fixture, "__file__", str(tmp_path / "build_eru_fixture.py")
    )
    monkeypatch.setattr(build_eru_fixture, "load_benchmark", lambda: benchmark)

    def unexpected_model(_cache: str) -> None:
        pytest.fail(
            "An unrelated checkpoint must be rejected before model access"
        )

    monkeypatch.setattr(build_eru_fixture, "LocalEru", unexpected_model)
    with pytest.raises(ValueError, match="Eru progress source changed"):
        asyncio.run(build_eru_fixture.generate(str(tmp_path)))

    assert output.read_text(encoding="utf-8") == original


def test_phrase_builder_rejects_an_empty_normalized_identity_before_model_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    benchmark = load_benchmark()
    first, *others = benchmark.documents
    invalid_fact = Fact(
        subject="!!", predicate="appears on", object="Invoice 12"
    )
    changed = benchmark.model_copy(
        update={
            "documents": (
                first.model_copy(update={"facts": (invalid_fact,)}),
                *others,
            )
        },
    )
    monkeypatch.setattr(build_phrase_fixture, "load_benchmark", lambda: changed)

    def unexpected_model(_cache: str) -> None:
        pytest.fail(
            "An empty phrase identity must be rejected before model access"
        )

    monkeypatch.setattr(
        build_phrase_fixture, "LocalEmbeddings", unexpected_model
    )
    output = tmp_path / "phrases.json"
    with pytest.raises(ValueError, match="Empty normalized phrase identity"):
        asyncio.run(build_phrase_fixture.generate(output, "unused"))

    assert not output.exists()


def _write_hotpot_source(path: Path) -> None:
    contexts = [
        (f"Context {index}", [f"Candidate {index}."]) for index in range(10)
    ]
    rows = [
        {
            "_id": f"{kind}-{index}",
            "type": kind,
            "level": "hard",
            "question": f"Question {kind}-{index}?",
            "context": contexts,
            "supporting_facts": [("Context 1", 0), ("Context 2", 0)],
            "answer": "secret-answer",
        }
        for kind in ("bridge", "comparison")
        for index in range(22)
    ]
    path.write_text(json.dumps(rows), encoding="utf-8")


def test_hotpot_stages_resume_the_same_sample_and_reuse_completed_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source.json"
    _write_hotpot_source(source)
    output = tmp_path / "hotpotqa.json"
    embedded_requests: list[EmbedTexts] = []
    reranked: list[str] = []

    class Embeddings:
        def __init__(self, path: str) -> None:
            assert path == "unused"

        async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
            assert len(request.texts) <= 16
            assert not any("secret-answer" in text for text in request.texts)
            embedded_requests.append(request)
            return EmbeddedTexts(
                profile_id=_PROFILE, vectors=(_VECTOR,) * len(request.texts)
            )

    class Reranker:
        profile_id = _PROFILE

        def __init__(self, path: str, *, backend: str) -> None:
            assert path == "unused" and backend == "bge"

        async def scores(
            self, query: str, documents: tuple[str, ...]
        ) -> tuple[float, ...]:
            assert documents == tuple(
                f"Context {i}\nCandidate {i}." for i in range(10)
            )
            reranked.append(query)
            return (0.25,) * len(documents)

    monkeypatch.setattr(build_hotpot_fixture, "LocalEmbeddings", Embeddings)
    monkeypatch.setattr(build_hotpot_fixture, "LocalReranker", Reranker)
    asyncio.run(
        build_hotpot_fixture.generate(source, output, "unused", "embed")
    )
    embedded = HotpotCache.model_validate_json(output.read_bytes())
    for kind in ("bridge", "comparison"):
        expected = sorted(
            (f"{kind}-{index}" for index in range(22)),
            key=lambda key: hashlib.sha256(key.encode()).hexdigest(),
        )[:20]
        assert [q.id for q in embedded.questions if q.kind == kind] == expected
    assert len(embedded.vectors) == 50

    missing = embedded.questions[0].question
    resume = embedded.vectors.copy()
    del resume[vector_key(missing, query=True)]
    output.write_text(
        embedded.model_copy(update={"vectors": resume}).model_dump_json()
    )
    embedded_requests.clear()
    asyncio.run(
        build_hotpot_fixture.generate(source, output, "unused", "embed")
    )
    assert [request.texts for request in embedded_requests] == [(missing,)]
    assert HotpotCache.model_validate_json(output.read_bytes()) == embedded

    asyncio.run(
        build_hotpot_fixture.generate(source, output, "unused", "rerank")
    )
    complete = HotpotCache.model_validate_json(output.read_bytes())
    assert len(reranked) == len(embedded.questions)
    assert complete.vectors == embedded.vectors
    previous = output.read_bytes()
    reranked.clear()
    asyncio.run(
        build_hotpot_fixture.generate(source, output, "unused", "rerank")
    )
    assert reranked == []
    assert output.read_bytes() == previous


def test_eru_checkpoint_resumes_after_cancellation_with_the_same_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    benchmark = load_benchmark()
    original = benchmark.model_dump_json()
    output = tmp_path / "retrieval.json"
    output.write_text(original, encoding="utf-8")
    monkeypatch.setattr(
        build_eru_fixture, "__file__", str(tmp_path / "build_eru_fixture.py")
    )
    monkeypatch.setattr(build_eru_fixture, "load_benchmark", lambda: benchmark)
    extracted: list[str] = []
    recognized: list[RecognizeFacts] = []
    interrupt = True
    profile = _PROFILE

    class Model:
        profile_id = ""

        def __init__(self, path: str) -> None:
            assert path == str(tmp_path / "eru")

        async def extract(self, text: str) -> Projection:
            extracted.append(text)
            self.profile_id = profile
            return Projection(facts=(), candidates=0, rejected=0)

        async def recognize(self, request: RecognizeFacts) -> RecognizedFacts:
            if interrupt and recognized:
                raise asyncio.CancelledError
            recognized.append(request)
            return RecognizedFacts(indices=(0,))

    monkeypatch.setattr(build_eru_fixture, "LocalEru", Model)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(build_eru_fixture.generate(str(tmp_path)))
    assert extracted == [document.text for document in benchmark.documents]
    assert len(recognized) == 1
    assert output.read_text(encoding="utf-8") == original

    extracted.clear()
    interrupt = False
    asyncio.run(build_eru_fixture.generate(str(tmp_path)))
    assert extracted == [benchmark.documents[0].text]
    assert [request.query for request in recognized] == [
        query.text for query in benchmark.queries
    ]
    final = Benchmark.model_validate_json(output.read_bytes())
    assert final.knowledge is not None
    assert final.knowledge.profile == _PROFILE
    assert final.knowledge.documents == {
        document.id: () for document in benchmark.documents
    }
    assert final.knowledge_baseline == benchmark.knowledge_baseline
    assert final.recognition.model == f"local-eru:{_PROFILE}"
    for query, request in zip(benchmark.queries, recognized, strict=True):
        result = final.recognition.queries[query.id]
        assert result.facts == (request.facts[0].fact,)
        assert (
            result.prompt_sha256
            == hashlib.sha256(recognition_prompt(request).encode()).hexdigest()
        )

    sealed = output.read_bytes()
    profile = "0" * 64
    with pytest.raises(ValueError, match="Eru progress model profile changed"):
        asyncio.run(build_eru_fixture.generate(str(tmp_path)))
    assert output.read_bytes() == sealed


def test_phrase_builder_regenerates_the_reference_keys_and_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reference = PhraseVectors.model_validate_json(
        Path(__file__).with_name("retrieval_phrases.json").read_bytes()
    )
    seen: list[str] = []

    class Embeddings:
        def __init__(self, path: str) -> None:
            assert path == "unused"

        async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
            assert not request.query
            seen.extend(request.texts)
            return EmbeddedTexts(
                profile_id=reference.profile_id,
                vectors=tuple(
                    reference.vectors[text] for text in request.texts
                ),
            )

    monkeypatch.setattr(build_phrase_fixture, "LocalEmbeddings", Embeddings)
    output = tmp_path / "phrases.json"
    asyncio.run(build_phrase_fixture.generate(output, "unused"))

    assert seen == sorted(reference.vectors)
    assert PhraseVectors.model_validate_json(output.read_bytes()) == reference


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))
