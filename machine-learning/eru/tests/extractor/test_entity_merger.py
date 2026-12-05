"""Tests for the default entity merger component."""

from __future__ import annotations

from eru.common.types import (
    EntityMention,
    ExtractedCandidate,
    SemanticEntity,
    SemanticNormalization,
)
from eru.extractor.entity_merger import DefaultEntityMerger


def test_merge_without_normalization_rules() -> None:
    """Validates consolidation when no grounding rules are present."""
    merger = DefaultEntityMerger()
    candidates = [
        ExtractedCandidate(
            text="CENTCOM",
            labels=["ORG"],
            mentions=[
                EntityMention(
                    text="CENTCOM", start_char=10, end_char=17, score=0.9
                )
            ],
            confidence=0.9,
            metadata={"source": "initial", "mention_count": 99},
        ),
        ExtractedCandidate(
            text="CENTCOM",
            labels=["MILITARY"],
            mentions=[
                EntityMention(
                    text="CENTCOM", start_char=0, end_char=7, score=0.8
                )
            ],
            confidence=0.8,
            metadata={"source": "reviewed", "trace": {"offset": [0, 7]}},
        ),
    ]

    result = merger.merge(candidates, references=None, normalization=None)

    assert len(result) == 1
    entity = result[0]
    assert entity.canonical_name == "CENTCOM"
    assert entity.labels == ["MILITARY", "ORG"]
    assert entity.confidence == 0.9
    assert len(entity.mentions) == 2
    assert entity.mentions[0].start_char == 0
    assert entity.metadata == {
        "source": "reviewed",
        "trace": {"offset": [0, 7]},
        "mention_count": 2,
    }


def test_merge_with_normalization_rules() -> None:
    """Cluster grounded aliases while preserving the first candidate order."""
    canonical_name = "United States Central Command"
    normalization = SemanticNormalization(
        entities=[
            SemanticEntity(
                canonical_name=canonical_name,
                aliases=["CENTCOM", "USCENTCOM"],
                canonical_label="ORGANIZATION",
            )
        ]
    )
    merger = DefaultEntityMerger()
    candidates = [
        ExtractedCandidate(text="Zeta", labels=["PROJECT"]),
        ExtractedCandidate(
            text="CENTCOM",
            labels=["MILITARY"],
            mentions=[
                EntityMention(
                    text="CENTCOM", start_char=0, end_char=7, score=0.85
                )
            ],
            confidence=0.85,
        ),
        ExtractedCandidate(text="USCENTCOM", labels=["MILITARY"]),
    ]

    result = merger.merge(
        candidates,
        references=None,
        normalization=normalization,
    )

    assert [entity.canonical_name for entity in result] == [
        "Zeta",
        canonical_name,
    ]
    assert result[1].labels == ["MILITARY", "ORGANIZATION"]


if __name__ == "__main__":
    import sys

    import pytest

    sys.exit(pytest.main(["--import-mode=importlib", __file__]))
