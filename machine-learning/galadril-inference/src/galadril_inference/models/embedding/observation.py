"""Content identity of the loaded Qwen3-VL processor and weights."""

from galadril_pipeline.embedding_profiles import Encoder

from .qwen_vl import QwenObservation


def observed_encoder(facts: "QwenObservation") -> Encoder:
    """Describe the loaded Qwen adapter without trusting deployment labels."""
    return Encoder.observe(
        model=facts.model,
        revision=facts.revision,
        artifact_sha256=facts.artifact_sha256,
        modalities=("image", "text"),
        preprocessing=facts.processor,
        tokenizer=facts.tokenizer,
        pooling="last-active-token-mrl-v1",
        normalization="l2",
        instruction=facts.instruction,
        parameters={
            "dimensions": str(facts.dimensions),
            "precision": facts.precision,
            "max_length": str(facts.max_length),
            "min_pixels": str(facts.min_pixels),
            "max_pixels": str(facts.max_pixels),
            "thumbnail": str(facts.thumbnail),
            "template": "system-user-generation-v1",
            "image_mode": "RGB",
            "image_processor": facts.image_processor,
            "transformers": facts.transformers_version,
            "torch": facts.torch_version,
            "padding": "right",
            "attention": "sdpa",
            "truncation": "disabled",
        },
    )
