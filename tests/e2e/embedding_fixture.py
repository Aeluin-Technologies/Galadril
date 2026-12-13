"""Operator-approved replay spaces for the isolated E2E stack."""

import hashlib
from typing import Literal

from galadril_pipeline.embedding_profiles import EmbeddingProfile, Encoder

_RECORDING_SHA256 = (
    "df94b9fbcdb814ab1e71a7e20e4e8c5903b97aa4cebdaaf7489b0d0b11ac1d7d"
)
_PHRASES_SHA256 = (
    "d7e9111fffae018e24f9f6fe63b070302ce99612fcd82a3a303f60730fc5d4c0"
)


def _profile(
    artifact: str, order: Literal["forward", "reverse"]
) -> EmbeddingProfile:
    def encoder(role: Literal["query", "index"]) -> Encoder:
        return Encoder.observe(
            model=f"e2e.replay.{role}",
            revision="v1",
            artifact_sha256=artifact,
            modalities=("text",),
            preprocessing="utf8-verbatim",
            tokenizer="sha256-role-prefixed-text",
            pooling="recorded-unit-vector",
            normalization="l2",
            parameters={"dimensions": "1024", "coordinate_order": order},
            instruction="1:" if role == "query" else "0:",
        )

    return EmbeddingProfile.create(
        query=encoder("query"),
        index=encoder("index"),
        dimension=1024,
        metric="cosine",
    )


def replay_profiles(
    *,
    recording_sha256: str = _RECORDING_SHA256,
    phrases_sha256: str = _PHRASES_SHA256,
) -> tuple[EmbeddingProfile, EmbeddingProfile]:
    """Bind the ordered pair of binary digests and prefer the larger space ID."""
    artifact = hashlib.sha256(
        bytes.fromhex(recording_sha256) + bytes.fromhex(phrases_sha256)
    ).hexdigest()
    forward = _profile(artifact, "forward")
    reverse = _profile(artifact, "reverse")
    if forward.space_id > reverse.space_id:
        return forward, reverse
    return reverse, forward
