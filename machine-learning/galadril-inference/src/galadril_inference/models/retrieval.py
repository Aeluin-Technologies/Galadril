"""Trusted native retrieval adapters for immutable, offline Vision actors."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import TYPE_CHECKING

from galadril_pipeline.embedding_profiles import Encoder
from galadril_pipeline.model_contracts import (
    EmbeddingInput,
    EmbeddingOutput,
    ModelPlan,
    RayTarget,
    RerankingInput,
    RerankingOutput,
)

from galadril_inference.common.types import PredictionRequest

if TYPE_CHECKING:
    from .embedding.qwen3 import Qwen3EmbeddingModel
    from .embedding.qwen_vl import Qwen3VLEmbeddingModel
    from .qwen_reranking import QwenRerankerModel
    from .reranking import BgeRerankerModel


class ResidentRetrieval:
    """One compatible native model per actor, without dynamic code discovery."""

    def __init__(self) -> None:
        self.total_tokens: int | None = None
        self._text: Qwen3EmbeddingModel | None = None
        self._visual: Qwen3VLEmbeddingModel | None = None
        self._ranker: BgeRerankerModel | QwenRerankerModel | None = None

    def execute(
        self,
        directory: Path,
        target: RayTarget,
        plan: ModelPlan,
        request: EmbeddingInput | RerankingInput,
    ) -> EmbeddingOutput | RerankingOutput:
        """Only open already verified snapshots. Never download replacement assets."""
        self.total_tokens = None
        if isinstance(request, RerankingInput):
            return self._rank(directory, target, request)
        profile = plan.embedding_profile
        if profile is None:
            raise ValueError("Missing encoder profile")
        encoder = profile.query if request.query else profile.index
        if target.runtime == "qwen3-vl":
            vectors = self._visual_vectors(
                directory, encoder, profile.dimension, request
            )
        elif target.runtime == "qwen3":
            vectors = self._text_vectors(
                directory, encoder, profile.dimension, request
            )
        else:
            raise ValueError("Unsupported embedding runtime")
        result = EmbeddingOutput(
            vectors=vectors, profile_id=encoder.execution_id, encoder=encoder
        )
        result.verify(request)
        return result

    def _visual_vectors(
        self,
        directory: Path,
        encoder: Encoder,
        width: int,
        request: EmbeddingInput,
    ) -> tuple[tuple[float, ...], ...]:
        from .embedding.observation import observed_encoder
        from .embedding.qwen_vl import Qwen3VLEmbeddingModel

        images = tuple(
            base64.b64decode(image, validate=True)
            if image is not None
            else None
            for image in request.images
        )
        if self._visual is None:
            model = Qwen3VLEmbeddingModel(
                dimensions=width,
                compute_type=encoder.parameters["precision"],
                instruction=encoder.instruction,
            )
            model.load(str(directory), local_snapshot=True)
            self._visual = model
        if observed_encoder(self._visual.observation) != encoder:
            raise ValueError("Unexpected visual encoder")
        vectors = tuple(
            self._visual.embed(text, query=request.query, image=image)
            for text, image in zip(
                request.texts,
                images or (None,) * len(request.texts),
                strict=True,
            )
        )
        if observed_encoder(self._visual.observation) != encoder:
            raise ValueError("Changed visual encoder")
        return vectors

    def _text_vectors(
        self,
        directory: Path,
        encoder: Encoder,
        width: int,
        request: EmbeddingInput,
    ) -> tuple[tuple[float, ...], ...]:
        from .embedding.qwen3 import Qwen3EmbeddingModel

        observed = Encoder.observe(
            model="Qwen/Qwen3-Embedding-0.6B-GGUF",
            revision="370f27d7550e0def9b39c1f16d3fbaa13aa67728",
            artifact_sha256=directory.name,
            modalities=("text",),
            preprocessing="query-instruct-v1",
            tokenizer="gguf",
            pooling="last",
            normalization="l2",
            parameters={
                "precision": "q8_0",
                "dimensions": str(width),
                "max_length": "8192",
            },
            instruction=encoder.instruction if request.query else "",
        )
        if observed != encoder or any(request.images):
            raise ValueError("Unexpected text encoder")
        if self._text is None:
            model = Qwen3EmbeddingModel()
            model.load(
                str(directory),
                compute_type="q8_0",
                n_ctx=8192,
                n_gpu_layers=0,
                local_snapshot=True,
            )
            self._text = model
        vectors, self.total_tokens = self._text.pooled_batch(
            request.texts, dimensions=width, instruction=encoder.instruction
        )
        return vectors

    def _rank(
        self, directory: Path, target: RayTarget, request: RerankingInput
    ) -> RerankingOutput:
        from .qwen_reranking import QwenRerankerModel
        from .reranking import BgeRerankerModel

        if target.runtime not in {"bge", "qwen-reranker"}:
            raise ValueError("Unsupported reranker")
        if self._ranker is None:
            model = (
                BgeRerankerModel()
                if target.runtime == "bge"
                else QwenRerankerModel()
            )
            model.load(str(directory), local_snapshot=True)
            self._ranker = model
        result = self._ranker.predict(
            PredictionRequest(
                model_name=self._ranker.meta().name,
                features={
                    "query": request.query,
                    "documents": request.documents,
                },
            )
        )
        output = RerankingOutput.model_validate_json(
            json.dumps(result.prediction)
        )
        output.verify(request)
        if output.profile_id != self._ranker.profile_id:
            raise ValueError("Changed reranking identity")
        return output
