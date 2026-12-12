"""Synthetic asymmetric Registry approval used only by graph tests."""

from galadril_pipeline.embedding_profiles import EmbeddingProfile, Encoder


def graph_profile(version: str = "1") -> EmbeddingProfile:
    def role(name: str) -> Encoder:
        return Encoder.observe(
            model="fixture",
            revision=version,
            artifact_sha256="b" * 64,
            modalities=("text",),
            preprocessing="synthetic",
            tokenizer="synthetic",
            pooling="synthetic",
            normalization="l2",
            parameters={"dimensions": "4"},
            instruction=name,
        )

    return EmbeddingProfile.create(
        query=role("query"), index=role("index"), dimension=4, metric="cosine"
    )
