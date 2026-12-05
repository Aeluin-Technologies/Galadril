"""Tests for base Outlines structured generation core class logic."""

from __future__ import annotations

import pytest
from eru.common.exceptions import (
    ReasoningError,
    ReferenceResolutionError,
    SemanticNormalizationError,
)
from eru.common.types import (
    EntityMention,
    ExtractedCandidate,
    ReferenceCluster,
    ReferenceResolution,
    SemanticEntity,
    SemanticNormalization,
)
from eru.llm.outlines_base import OutlinesGenerator, StructuredBackend
from eru.llm.reference_resolver import OutlinesReferenceResolver
from eru.llm.semantic_normalizer import OutlinesSemanticNormalizer
from pydantic import BaseModel, ValidationError


class SamplePayload(BaseModel):
    """Schema requested by the caller."""

    active: bool


class BackendPayload(BaseModel):
    """Compatible payload using a model class owned by the backend."""

    active: bool


@pytest.mark.parametrize(
    "payload",
    [
        '{"active": true}',
        {"active": True},
        BackendPayload(active=True),
    ],
    ids=["json", "mapping", "backend-model"],
)
def test_generate_validates_backend_payloads(payload: object) -> None:
    """Forward the request budget and return the caller's validated schema."""

    def model(
        prompt: str, schema: type[BaseModel], *, max_new_tokens: int
    ) -> object:
        assert prompt == "prompt"
        assert schema is SamplePayload
        assert max_new_tokens == 72
        return payload

    generator = OutlinesGenerator(model=model, max_new_tokens=72)
    result = generator.generate("prompt", SamplePayload)
    assert isinstance(result, SamplePayload)
    assert result.active is True


def test_generate_raises_reasoning_error_on_validation_failure() -> None:
    """Ensures unexpected payload schemas raise explicit reasoning errors."""

    def model_returning_invalid(
        _prompt: str, _schema: type[BaseModel], *, max_new_tokens: int
    ) -> dict[str, str]:
        assert max_new_tokens == 1024
        return {"active": "not-a-boolean"}

    generator = OutlinesGenerator(model=model_returning_invalid)
    with pytest.raises(ReasoningError, match="output violates schema") as error:
        generator.generate("prompt", SamplePayload)
    assert isinstance(error.value.__cause__, ValidationError)


def test_generate_keeps_the_cause_of_backend_failure() -> None:
    """Preserve backend failures for callers handling a failed generation."""
    failure = RuntimeError("backend unavailable")

    def unavailable(*_args: object, **_kwargs: object) -> object:
        raise failure

    generator = OutlinesGenerator(model=unavailable)
    with pytest.raises(ReasoningError, match="generation failed") as error:
        generator.generate("prompt", SamplePayload)
    assert error.value.__cause__ is failure


def test_coreference_and_normalization_forward_their_own_budget() -> None:
    """Use validated coreference results as evidence for canonicalization."""

    def model(
        prompt: str, schema: type[BaseModel], *, max_new_tokens: int
    ) -> object:
        assert "Bea signed as Beatrice" in prompt
        if schema is ReferenceResolution:
            assert max_new_tokens == 72
            assert '"start_char": 0' in prompt
            return {
                "clusters": [
                    {"canonical_mention": "Beatrice", "mentions": ["Bea"]}
                ]
            }

        assert schema is SemanticNormalization
        assert max_new_tokens == 96
        assert '"canonical_mention": "Beatrice"' in prompt
        return {
            "entities": [
                {
                    "canonical_name": "Beatrice",
                    "aliases": ["Bea"],
                    "canonical_label": "PERSON",
                }
            ]
        }

    text = "Bea signed as Beatrice"
    candidates = [
        ExtractedCandidate(
            text="Bea",
            labels=["PERSON"],
            mentions=[
                EntityMention(text="Bea", start_char=0, end_char=3, score=1),
                EntityMention(
                    text="Beatrice", start_char=14, end_char=22, score=1
                ),
            ],
        )
    ]
    references = OutlinesReferenceResolver(model, max_new_tokens=72).resolve(
        text, candidates
    )
    normalized = OutlinesSemanticNormalizer(model, max_new_tokens=96).normalize(
        text, candidates, references
    )
    assert [cluster.canonical_mention for cluster in references.clusters] == [
        "Beatrice"
    ]
    assert [entity.aliases for entity in normalized.entities] == [["Bea"]]


def _backend_returning(payload: object) -> StructuredBackend:
    def backend(
        _prompt: str, _schema: type[BaseModel], *, max_new_tokens: int
    ) -> object:
        return payload

    return backend


def _candidate(name: str, start: int, end: int) -> ExtractedCandidate:
    return ExtractedCandidate(
        text=name,
        labels=["PERSON"],
        mentions=[
            EntityMention(text=name, start_char=start, end_char=end, score=1)
        ],
    )


def _references(canonical_mention: str, *mentions: str) -> ReferenceResolution:
    return ReferenceResolution(
        clusters=[
            ReferenceCluster(
                canonical_mention=canonical_mention, mentions=list(mentions)
            )
        ]
    )


@pytest.mark.parametrize(
    "text",
    [
        "🌿 Élia rédige. Elle signe.",
        "🌿 Élia rédige. Elles écrivent et Elle signe.",
    ],
)
def test_reference_resolution_preserves_unicode_mentions_and_source_pronouns(
    text: str,
) -> None:
    """Retain an extracted representative and a copied, unextracted pronoun."""
    proposal = _references("Élia", "Elle")
    resolver = OutlinesReferenceResolver(_backend_returning(proposal))

    result = resolver.resolve(text, [_candidate("Élia", 2, 6)])

    assert result == proposal


@pytest.mark.parametrize(
    ("canonical_mention", "mentions"),
    [
        ("Alder", ["Aster"]),
        ("Aster", ["Birch"]),
        ("Aster", ["he"]),
        ("Aster", ["e"]),
        ("Aster", [""]),
    ],
    ids=[
        "unextracted-representative",
        "missing-mention",
        "word-fragment",
        "combining-mark",
        "empty-mention",
    ],
)
def test_reference_resolution_rejects_unproven_mentions(
    canonical_mention: str, mentions: list[str]
) -> None:
    proposal = _references(canonical_mention, *mentions)
    resolver = OutlinesReferenceResolver(_backend_returning(proposal))

    with pytest.raises(ReferenceResolutionError) as failure:
        resolver.resolve(
            "Aster greeted Alder. She wrote e\u0301lan.",
            [_candidate("Aster", 0, 5)],
        )

    assert "Aster" not in str(failure.value)
    assert "Birch" not in str(failure.value)


@pytest.mark.parametrize(("start", "end"), [(-1, 4), (0, 5), (5, 5), (5, 22)])
def test_reference_representative_requires_an_exact_extracted_span(
    start: int, end: int
) -> None:
    """A text match elsewhere in the source cannot validate a bad interval."""
    candidate = _candidate("Aster", start, end)
    resolver = OutlinesReferenceResolver(
        _backend_returning(_references("Aster"))
    )

    with pytest.raises(ReferenceResolutionError):
        resolver.resolve("Meet Aster next.", [candidate])


@pytest.mark.parametrize(
    ("canonical_name", "aliases"),
    [
        ("Bea", []),
        ("Beatrice Marchand", ["Bea"]),
        ("Beatrice Marchand", ["Bea", "Elle"]),
    ],
    ids=["already-observed", "expanded-canonical-name", "corroborated-pronoun"],
)
def test_semantic_normalization_accepts_grounded_names_and_aliases(
    canonical_name: str, aliases: list[str]
) -> None:
    entity = SemanticEntity(
        canonical_name=canonical_name, canonical_label="PERSON", aliases=aliases
    )
    proposal = SemanticNormalization(entities=[entity])
    normalizer = OutlinesSemanticNormalizer(_backend_returning(proposal))

    result = normalizer.normalize(
        "Bea rédige. Elle signe.",
        [_candidate("Bea", 0, 3)],
        _references("Bea", "Elle"),
    )

    assert result == proposal


@pytest.mark.parametrize(
    ("canonical_name", "aliases"),
    [
        ("Aster", ["Alder"]),
        ("Aster", ["Birch"]),
        ("Unbound name", []),
        (" ", ["Aster"]),
    ],
    ids=[
        "not-provided-as-mention",
        "absent-source",
        "unbound-canonical",
        "blank-canonical",
    ],
)
def test_semantic_normalization_rejects_unproven_aliases_and_detached_names(
    canonical_name: str, aliases: list[str]
) -> None:
    entity = SemanticEntity(
        canonical_name=canonical_name, canonical_label="PERSON", aliases=aliases
    )
    normalizer = OutlinesSemanticNormalizer(
        _backend_returning(SemanticNormalization(entities=[entity]))
    )

    with pytest.raises(SemanticNormalizationError) as failure:
        normalizer.normalize(
            "Aster greeted Alder.",
            [_candidate("Aster", 0, 5)],
            _references("Aster"),
        )

    assert "Aster" not in str(failure.value)
    assert "Alder" not in str(failure.value)


def test_semantic_normalization_checks_references_before_model_invocation() -> (
    None
):
    def backend(*_args: object, **_kwargs: object) -> object:
        pytest.fail("Generation must not consume uncorroborated references")

    normalizer = OutlinesSemanticNormalizer(backend)

    with pytest.raises(SemanticNormalizationError):
        normalizer.normalize(
            "Aster greeted Alder.",
            [_candidate("Aster", 0, 5)],
            _references("Aster", "Birch"),
        )


def test_empty_proposals_require_no_source_mentions() -> None:
    references = ReferenceResolution(clusters=[])
    normalization = SemanticNormalization(entities=[])
    resolver = OutlinesReferenceResolver(_backend_returning(references))
    normalizer = OutlinesSemanticNormalizer(_backend_returning(normalization))

    result = resolver.resolve("Nothing to normalize.", [])

    assert result == references
    assert (
        normalizer.normalize("Nothing to normalize.", [], result)
        == normalization
    )


if __name__ == "__main__":
    import sys

    import pytest

    sys.exit(pytest.main(["--import-mode=importlib", __file__]))
