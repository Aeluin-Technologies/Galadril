"""Exercise the complete upstream index and retriever with local inference adapters."""

import hashlib
import logging
from importlib import import_module
from pathlib import Path
from typing import Protocol, runtime_checkable

import pytest
from galadril_scribe.official_hipporag import (
    EvidenceLink,
    OfficialHippoRAG,
    OfficialViewCache,
    ViewScope,
)
from galadril_scribe.retrieval import Fact, Passage
from galadril_scribe.retrieval_contracts import GraphLink, RankPassages
from hipporag import HippoRAG
from hipporag.utils.config_utils import BaseConfig
from hipporag.utils.misc_utils import QuerySolution, extract_entity_nodes
from pydantic import BaseModel


@runtime_checkable
class _TokenFieldResolver(Protocol):
    def __call__(self, config: BaseConfig, base_url: str, /) -> object: ...


class _PinnedSources(BaseModel):
    commit: str
    files: dict[str, str]
    patched_files: dict[str, str]


def _output_token_field(config: BaseConfig, base_url: str) -> str:
    resolve: object = getattr(
        import_module("hipporag.llm.gateways"), "chat_max_tokens_key", None
    )
    assert isinstance(resolve, _TokenFieldResolver)
    field = resolve(config, base_url)
    assert isinstance(field, str)
    return field


@pytest.mark.parametrize(
    ("base_url", "expected"),
    [
        ("https://api.openai.com/v1", "max_completion_tokens"),
        ("https://API.OPENAI.COM/v1", "max_completion_tokens"),
        ("https://api.openai.com.attacker.example/v1", "max_tokens"),
        ("https://attacker.example/api.openai.com", "max_tokens"),
        ("https://api.openai.com@attacker.example/v1", "max_tokens"),
        ("https://attacker.example/?host=api.openai.com", "max_tokens"),
    ],
)
def test_output_token_parameter_uses_the_endpoint_hostname(
    base_url: str, expected: str
) -> None:
    assert _output_token_field(BaseConfig(), base_url) == expected


def test_malformed_triples_keep_private_content_out_of_logs(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    logger = logging.getLogger("hipporag.utils.misc_utils")
    monkeypatch.setattr(logger, "handlers", [caplog.handler])
    monkeypatch.setattr(logger, "propagate", False)
    entities, per_chunk = extract_entity_nodes(
        [[("private\r\nFORGED RECORD",)]]
    )
    assert entities == []
    assert per_chunk == [[]]
    assert len(caplog.records) == 1
    assert "private" not in caplog.text
    assert "FORGED RECORD" not in caplog.text


def test_output_token_parameter_preserves_explicit_override() -> None:
    config = BaseConfig(llm_supports_max_completion_tokens=True)
    assert (
        _output_token_field(config, "https://gateway.example/v1")
        == "max_completion_tokens"
    )


def test_official_sources_match_pinned_checksums() -> None:
    root = Path(__file__).parents[3] / "third_party" / "hipporag" / "upstream"
    provenance = _PinnedSources.model_validate_json(
        (root / "PROVENANCE.json").read_bytes()
    )
    assert provenance.commit == "d5c8329422e0a0b834a15874545cb6a74b4f9b26"
    assert len(provenance.files) >= 60
    for name, digest in provenance.files.items():
        expected = provenance.patched_files.get(name, digest)
        assert (
            hashlib.sha256((root / name).read_bytes()).hexdigest() == expected
        )


def corpus() -> tuple[Passage, ...]:
    return (
        Passage(
            id="alice",
            text="Alice works at Lab",
            dense_score=0.9,
            facts=(Fact(subject="Alice", predicate="works at", object="Lab"),),
        ),
        Passage(
            id="lorraine",
            text="Institute is in Lorraine",
            dense_score=0.2,
            facts=(
                Fact(subject="Institute", predicate="is in", object="Lorraine"),
            ),
        ),
        Passage(
            id="decoy",
            text="Malice works at Factory",
            dense_score=0.8,
            facts=(
                Fact(subject="Malice", predicate="works at", object="Factory"),
            ),
        ),
    )


def test_graph_runtime_does_not_pull_in_cuda() -> None:
    import torch

    assert torch.version.cuda is None


def test_ambiguous_fact_serialization_cannot_replace_passage_embedding_input() -> (
    None
):
    with pytest.raises(ValueError, match="serialization"):
        OfficialHippoRAG.embedding_inputs(
            (
                Passage(
                    id="literal",
                    text="('alice', 'owns', 'lab')",
                    facts=(
                        Fact(subject="Alice", predicate="owns", object="Lab"),
                    ),
                ),
            )
        )


def vectors(texts: tuple[str, ...]) -> dict[str, tuple[float, ...]]:
    return {
        text: tuple(
            (byte + 1) / 256
            for byte in hashlib.sha256(text.encode()).digest()[:4]
        )
        for text in texts
    }


def test_missing_authority_never_reuses_a_previous_index() -> None:
    """Unscoped callers cannot borrow a previous request's vectors."""
    passages = corpus()
    embeddings = vectors(OfficialHippoRAG.embedding_texts(passages))
    cache = OfficialViewCache()
    try:
        for _ in range(2):
            cache.rank(
                passages,
                embeddings,
                profile="a" * 64,
                links=(),
                query="Alice",
                query_vector=(1.0, 0.0, 0.0, 0.0),
                recognized=(),
            )
        assert cache.builds == 2
    finally:
        cache.close()


def test_repeated_query_uses_the_current_vector_on_a_warm_view() -> None:
    """A reusable passage index must not retain the last query's seeds."""
    passages = corpus()
    embeddings = vectors(OfficialHippoRAG.embedding_texts(passages))
    scope = ViewScope("tenant", b"p" * 32, b"r" * 32)

    def rank(
        view: OfficialViewCache, vector: tuple[float, ...]
    ) -> list[tuple[str, float]]:
        return view.rank(
            passages,
            embeddings,
            profile="a" * 64,
            scope=scope,
            links=(),
            query="same question",
            query_vector=vector,
            recognized=(),
        )

    warm = OfficialViewCache()
    fresh = OfficialViewCache()
    try:
        first = rank(warm, embeddings[passages[0].text])
        changed = embeddings[passages[1].text]
        expected = rank(fresh, changed)
        assert first != expected
        assert rank(warm, changed) == expected
        assert warm.builds == 1
    finally:
        warm.close()
        fresh.close()


def test_changed_vectors_cannot_be_masked_by_a_warm_index() -> None:
    """A missing vector must be rejected even when passage text is unchanged."""
    passages = corpus()
    embeddings = vectors(OfficialHippoRAG.embedding_texts(passages))
    cache = OfficialViewCache()

    def rank() -> None:
        cache.rank(
            passages,
            embeddings,
            scope=ViewScope("tenant", b"p" * 32, b"r" * 32),
            profile="a" * 64,
            links=(),
            query="Alice",
            query_vector=(1.0, 0.0, 0.0, 0.0),
            recognized=(),
        )

    try:
        rank()
        del embeddings[passages[0].text]
        with pytest.raises(ValueError, match="embeddings"):
            rank()
    finally:
        cache.close()


def test_warm_view_reuses_index_and_changed_authorized_scope_rebuilds_it() -> (
    None
):
    passages = corpus()
    embeddings = vectors(OfficialHippoRAG.embedding_texts(passages))
    cache = OfficialViewCache()
    scope = ViewScope("tenant", b"p" * 32, b"r" * 32)
    try:
        for query in ("Alice", "Where does Alice work?"):
            cache.rank(
                passages,
                embeddings,
                scope=scope,
                profile="a" * 64,
                links=(),
                query=query,
                query_vector=(1.0, 0.0, 0.0, 0.0),
                recognized=(passages[0].facts[0],),
            )
        assert cache.builds == 1
        result = cache.rank(
            passages[:1],
            embeddings,
            scope=scope,
            profile="a" * 64,
            links=(),
            query="Alice",
            query_vector=(1.0, 0.0, 0.0, 0.0),
            recognized=(),
        )
        assert cache.builds == 2
        assert {identifier for identifier, _ in result} == {"alice"}
    finally:
        cache.close()


def test_authority_revision_and_vector_changes_each_force_a_fresh_index() -> (
    None
):
    """Keep content fixed while varying each independent input to reuse."""
    cache = OfficialViewCache()
    passages = corpus()
    embeddings = vectors(OfficialHippoRAG.embedding_texts(passages))

    def rank(scope: ViewScope, profile: str = "a" * 64) -> None:
        cache.rank(
            passages,
            embeddings,
            profile=profile,
            scope=scope,
            links=(),
            query="Alice",
            query_vector=(1.0, 0.0, 0.0, 0.0),
            recognized=(),
        )

    try:
        rank(ViewScope("tenant", b"p" * 32, b"r" * 32))
        rank(ViewScope("other", b"p" * 32, b"r" * 32))
        rank(ViewScope("other", b"s" * 32, b"r" * 32))
        scope = ViewScope("other", b"s" * 32, b"t" * 32)
        rank(scope)
        rank(scope, "b" * 64)
        embeddings[passages[0].text] = (1.0, 0.0, 0.0, 0.0)
        rank(scope, "b" * 64)
        assert cache.builds == 6
        rank(scope, "b" * 64)
        assert cache.builds == 6
    finally:
        cache.close()


def test_official_index_retrieve_and_delete_use_upstream_package(
    tmp_path: Path,
) -> None:
    passages = corpus()
    texts = OfficialHippoRAG.embedding_texts(passages)
    with OfficialHippoRAG(
        tmp_path, passages, vectors(texts), profile="a" * 64
    ) as engine:
        assert engine.implementation_module == "hipporag.HippoRAG"
        result = engine.retrieve(
            "Who employs Alice?",
            (1.0, 0.0, 0.0, 0.0),
            recognized=(passages[0].facts[0],),
        )
        assert {identifier for identifier, _ in result} == {
            item.id for item in passages
        }
        assert engine.used_graph
        assert all(0 <= score <= 1 for _, score in result)
        engine.delete(("decoy",))
        assert {
            identifier
            for identifier, _ in engine.retrieve(
                "Alice", (1.0, 0.0, 0.0, 0.0), recognized=()
            )
        } == {"alice", "lorraine"}


def test_eskg_extension_preserves_authorized_explicit_links(
    tmp_path: Path,
) -> None:
    passages = corpus()[:2]
    links = (
        EvidenceLink(
            passage_id="alice", entity_id="entity-1", event_id="event-1"
        ),
        EvidenceLink(
            passage_id="lorraine", entity_id="entity-1", event_id="event-2"
        ),
    )
    with OfficialHippoRAG(
        tmp_path,
        passages,
        vectors(OfficialHippoRAG.embedding_texts(passages)),
        profile="a" * 64,
        links=links,
    ) as engine:
        assert engine.identity_link_count == 2
        assert (
            len(
                engine.retrieve(
                    "Alice",
                    (1.0, 0.0, 0.0, 0.0),
                    recognized=(passages[0].facts[0],),
                )
            )
            == 2
        )
    with pytest.raises(ValueError, match="scope"):
        OfficialHippoRAG(
            tmp_path / "forbidden",
            passages,
            vectors(OfficialHippoRAG.embedding_texts(passages)),
            profile="a" * 64,
            links=(
                EvidenceLink(
                    passage_id="forbidden",
                    entity_id="entity-1",
                    event_id="event-1",
                ),
            ),
        )


@pytest.mark.parametrize("difference", ["facts", "event", "entity", "missing"])
def test_ambiguous_occurrence_is_rejected_before_indexing(
    tmp_path: Path, difference: str
) -> None:
    """Equal bytes cannot transfer a different occurrence's graph influence."""
    first = corpus()[0]
    revision = Passage(
        id="private-revision",
        text=first.text,
        facts=() if difference == "facts" else first.facts,
    )
    links: tuple[EvidenceLink, ...] = (
        EvidenceLink(first.id, "private-entity", "private-event"),
    )
    if difference != "missing":
        links += (
            EvidenceLink(
                revision.id,
                "other" if difference == "entity" else "private-entity",
                "other" if difference == "event" else "private-event",
            ),
        )
    request_links = tuple(
        GraphLink(
            passage_id=link.passage_id,
            entity_id=link.entity_id,
            event_id=link.event_id,
        )
        for link in links
    )
    for pair in ((first, revision), (revision, first)):
        with pytest.raises(
            ValueError, match="Ambiguous graph occurrence"
        ) as rejected:
            RankPassages(
                query="Alice",
                strategy="hipporag2",
                passages=pair,
                eskg_links=request_links,
            )
        assert "private" not in str(rejected.value)
        assert "Alice" not in str(rejected.value)
        with pytest.raises(ValueError, match="^Ambiguous graph occurrence$"):
            OfficialHippoRAG(tmp_path, pair, {}, profile="a" * 64, links=links)
        assert not list(tmp_path.iterdir())
        assert (
            RankPassages(
                query="Alice", passages=pair, eskg_links=request_links
            ).passages
            == pair
        )


def test_equivalent_occurrences_keep_ids_and_scores_under_link_reordering(
    tmp_path: Path,
) -> None:
    """A shared chunk may represent equivalent revisions with separate references."""
    first = corpus()[0]
    second = Passage(id="revision", text=first.text, facts=first.facts)
    passages = (first, second, corpus()[1])
    links = tuple(
        EvidenceLink(identifier, "entity", event)
        for identifier, events in (
            (first.id, ("a", "b")),
            (second.id, ("b", "a")),
        )
        for event in events
    )
    with OfficialHippoRAG(
        tmp_path,
        passages,
        vectors(OfficialHippoRAG.embedding_texts(passages)),
        profile="a" * 64,
        links=links,
    ) as engine:
        result = engine.retrieve(
            "Alice", (1.0, 0.0, 0.0, 0.0), recognized=first.facts
        )
        assert engine.used_graph
        assert len(result) == len(passages)
        scores = dict(result)
        assert set(scores) == {item.id for item in passages}
        assert scores[first.id] == scores[second.id]
        assert engine.identity_link_count == 4
        engine.delete((first.id,))
        assert engine.identity_link_count == 2
        remaining = engine.retrieve(
            "Alice", (1.0, 0.0, 0.0, 0.0), recognized=first.facts
        )
        assert {key for key, _ in remaining} == {second.id, passages[2].id}


def test_duplicate_text_retains_distinct_source_ids_and_empty_recognition_is_dense(
    tmp_path: Path,
) -> None:
    passages = (
        Passage(id="one", text="Same evidence"),
        Passage(id="two", text="Same evidence"),
    )
    with OfficialHippoRAG(
        tmp_path,
        passages,
        vectors(OfficialHippoRAG.embedding_texts(passages)),
        profile="a" * 64,
    ) as engine:
        assert {
            identifier
            for identifier, _ in engine.retrieve(
                "evidence", (1.0, 0.0, 0.0, 0.0), recognized=()
            )
        } == {"one", "two"}


def test_missing_or_incompatible_embeddings_fail_before_upstream_index(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError, match="embedding"):
        OfficialHippoRAG(tmp_path, corpus(), {}, profile="a" * 64)


def test_upstream_ranking_without_scores_is_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Reject an incomplete ranking without publishing a scored passage."""
    passages = corpus()[:1]

    def no_scores(*_args: object, **_kwargs: object) -> list[QuerySolution]:
        return [QuerySolution(question="Alice", docs=[passages[0].text])]

    with OfficialHippoRAG(
        tmp_path,
        passages,
        vectors(OfficialHippoRAG.embedding_texts(passages)),
        profile="a" * 64,
    ) as engine:
        monkeypatch.setattr(HippoRAG, "retrieve", no_scores)
        with pytest.raises(ValueError, match="without scores"):
            engine.retrieve("Alice", (1.0, 0.0, 0.0, 0.0), recognized=())


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-s"]))
