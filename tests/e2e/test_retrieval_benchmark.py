"""An offline retrieval benchmark shares source identities with the ESKG oracle."""

import hashlib
import sys
from pathlib import Path

import pytest
from embedding_fixture import replay_profiles
from galadril_scribe.official_hipporag import triple
from galadril_scribe.retrieval_contracts import EmbedTexts
from retrieval_benchmark import (
    Benchmark,
    CachedEmbedder,
    PhraseVectors,
    evaluate,
    knowledge_metrics,
    load_benchmark,
    recall_at,
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_replay_checks_encoder_role_and_vector_space() -> None:
    """The same dimension cannot authorize a different execution or role."""
    data = load_benchmark()
    replay = CachedEmbedder(data)
    first, second = replay_profiles()
    assert first.space_id > second.space_id
    assert first.query.execution_id != first.index.execution_id
    sample = data.queries[0].text
    vectors: list[tuple[float, ...]] = []
    for profile in (first, second):
        response = await replay.embed(
            EmbedTexts(
                purpose="entity",
                query=True,
                texts=(sample,),
                execution_id=profile.query.execution_id,
            )
        )
        assert response.encoder == profile.query
        assert response.profile_id == profile.query.execution_id
        (vector,) = response.vectors
        assert len(vector) == profile.dimension == 1024
        vectors.append(vector)
    assert vectors[0] == vectors[1][::-1]
    assert vectors[0] != vectors[1]
    changed, _ = replay_profiles(recording_sha256="f" * 64)
    with pytest.raises(ValueError, match="Unapproved"):
        await replay.embed(
            EmbedTexts(
                query=True,
                texts=(sample,),
                execution_id=changed.query.execution_id,
            )
        )
    with pytest.raises(ValueError, match="Unapproved"):
        await replay.embed(
            EmbedTexts(
                query=True,
                texts=(sample,),
                execution_id=first.index.execution_id,
            )
        )


@pytest.mark.anyio
async def test_pinned_hipporag_inputs_include_recorded_phrases() -> None:
    """Resolve normalized subject and object phrases in both coordinate orders."""
    data = load_benchmark()
    replay = CachedEmbedder(data)
    phrases = PhraseVectors.model_validate_json(
        (
            Path(__file__).parent / "fixtures" / "retrieval_phrases.json"
        ).read_bytes()
    )
    document = data.documents[0]
    fact = document.facts[0]
    subject, _, obj = triple(fact)
    fact_text = f"{fact.subject} {fact.predicate} {fact.object}"
    expected = (
        data.vector(document.text),
        phrases.vectors[subject],
        phrases.vectors[obj],
        data.vector(fact_text),
    )
    for profile in replay_profiles():
        request = EmbedTexts(
            texts=(document.text, subject, obj, fact_text),
            execution_id=profile.index.execution_id,
        )
        response = await replay.embed(request)
        response.verify(request)
        assert response.encoder == profile.index
        reverse = profile.index.parameters["coordinate_order"] == "reverse"
        assert response.vectors == tuple(
            v[::-1] if reverse else v for v in expected
        )


@pytest.mark.anyio
async def test_phrase_recording_change_invalidates_pinned_execution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Changing even a serialization detail must invalidate the approved artifact."""
    data = load_benchmark()
    preferred, _ = replay_profiles()
    read = Path.read_bytes

    def modified(path: Path) -> bytes:
        raw = read(path)
        return raw + b"\n" if path.name == "retrieval_phrases.json" else raw

    monkeypatch.setattr(Path, "read_bytes", modified)
    replay = CachedEmbedder(data)
    with pytest.raises(ValueError, match="Unapproved"):
        await replay.embed(
            EmbedTexts(
                texts=(data.documents[0].text,),
                execution_id=preferred.index.execution_id,
            )
        )


def test_recall_counts_unique_relevant_documents_and_rejects_invalid_qrels() -> (
    None
):
    assert recall_at(["a", "a", "b"], {"a", "c"}, 5) == 0.5
    assert recall_at(["c", "a", "b"], {"a", "c"}, 2) == 1.0
    with pytest.raises(ValueError):
        recall_at([], set(), 5)


def test_benchmark_rejects_duplicate_source_rows(
    tmp_path: Path,
) -> None:
    root = Path(__file__).parent / "fixtures"
    source_bytes = (root / "retail.csv").read_bytes()
    source_with_duplicate = (
        source_bytes + source_bytes.splitlines(keepends=True)[1]
    )
    fixture = Benchmark.model_validate_json(
        (root / "retrieval.json").read_bytes()
    )
    updated = fixture.model_copy(
        update={
            "source_sha256": hashlib.sha256(source_with_duplicate).hexdigest()
        }
    )
    duplicate_root = tmp_path / "fixtures"
    duplicate_root.mkdir()
    (duplicate_root / "retail.csv").write_bytes(source_with_duplicate)
    (duplicate_root / "retrieval.json").write_text(updated.model_dump_json())

    with pytest.raises(ValueError, match="Duplicate ESKG source row"):
        load_benchmark(root=duplicate_root)


@pytest.mark.anyio
async def test_cached_models_and_graph_share_the_attributed_retail_source() -> (
    None
):
    benchmark = load_benchmark()
    assert benchmark.recognition.model.startswith("local-eru:")
    assert benchmark.knowledge is not None
    assert set(benchmark.knowledge.documents) == {
        document.id for document in benchmark.documents
    }
    for document in benchmark.documents:
        for fact in benchmark.knowledge.documents[document.id]:
            assert (
                fact.subject in document.text and fact.object in document.text
            )
    report = await evaluate(benchmark)
    assert report["queries"] >= 6
    for mode in ("lexical", "semantic", "hybrid", "hipporag2"):
        assert 0 <= report[mode] <= 1
    print(report)
    print("Eru", knowledge_metrics(benchmark, benchmark.knowledge))
    if benchmark.knowledge_baseline is not None:
        print(
            "Eru before",
            knowledge_metrics(benchmark, benchmark.knowledge_baseline),
        )
    print("Qwen reranker", await evaluate(benchmark, "qwen"))
    assert report["hipporag2"] + 1e-9 >= report["semantic"]


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-s"]))
