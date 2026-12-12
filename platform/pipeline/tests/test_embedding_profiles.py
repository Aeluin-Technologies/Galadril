"""Cross-language identity for one asymmetric multimodal profile."""

from pathlib import Path

import pytest
from galadril_pipeline.embedding_profiles import EmbeddingProfile, Encoder
from pydantic import ValidationError


def fixture() -> EmbeddingProfile:
    return EmbeddingProfile.model_validate_json(
        Path(__file__)
        .with_name("fixtures")
        .joinpath("embedding_profile.json")
        .read_bytes()
    )


def test_canonical_profile_matches_rust_and_separates_encoder_roles() -> None:
    profile = fixture()
    assert (
        profile.space_id
        == "fffa88a6d59ac70bd6949602b6317ede28fc1b774dfafa6a7798ba76f0caeba1"
    )
    assert profile.query.execution_id != profile.index.execution_id
    assert profile == EmbeddingProfile.create(
        query=profile.query,
        index=profile.index,
        dimension=1024,
        metric="cosine",
    )
    assert (
        profile.space_id
        != EmbeddingProfile.create(
            query=profile.index,
            index=profile.query,
            dimension=1024,
            metric="cosine",
        ).space_id
    )
    assert (
        profile.space_id
        != EmbeddingProfile.create(
            query=profile.query,
            index=profile.index,
            dimension=1024,
            metric="l2",
        ).space_id
    )
    assert (
        Encoder.observe(
            model=profile.query.model,
            revision=profile.query.revision,
            artifact_sha256=profile.query.artifact_sha256,
            modalities=("text",),
            preprocessing=profile.query.preprocessing,
            tokenizer=profile.query.tokenizer,
            pooling=profile.query.pooling,
            normalization="l2",
            parameters={"dimensions": "1024", "precision": "bf16"},
            instruction=profile.query.instruction,
        )
        == profile.query
    )


@pytest.mark.parametrize(
    "mutated",
    [
        {"model": "replacement"},
        {"revision": "renamed"},
        {"artifact_sha256": "a" * 64},
        {"instruction": "different"},
        {"tokenizer": "different"},
        {"modalities": ["text", "image"]},
        {"modalities": ["image", "image"]},
        {"parameters": {"precision": "int8"}},
        {"execution_id": "A" * 64},
    ],
)
def test_caller_cannot_relabel_encoder(mutated: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Encoder.model_validate(
            fixture().index.model_dump(mode="json") | mutated
        )


@pytest.mark.parametrize("dimension", [0, 4097, True, "1024"])
def test_profile_requires_strict_dimension(dimension: object) -> None:
    with pytest.raises(ValidationError):
        EmbeddingProfile.model_validate(
            fixture().model_dump(mode="json") | {"dimension": dimension}
        )


def test_even_a_rehashed_space_must_match_declared_encoder_widths() -> None:
    profile = fixture()
    with pytest.raises(ValidationError, match="dimensions"):
        EmbeddingProfile.create(
            query=profile.query,
            index=profile.index,
            dimension=2048,
            metric="cosine",
        )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
