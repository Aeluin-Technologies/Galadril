"""Tests for base Outlines structured generation core class logic."""

from __future__ import annotations

import pytest
from eru.common.exceptions import ReasoningError
from eru.common.types import (
    EntityMention,
    ExtractedCandidate,
    ReferenceResolution,
    SemanticNormalization,
)
from eru.llm.outlines_base import OutlinesGenerator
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


if __name__ == "__main__":
    import sys

    import pytest

    sys.exit(pytest.main(["--import-mode=importlib", __file__]))
