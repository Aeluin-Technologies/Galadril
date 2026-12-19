"""Offline benchmark builders. This target is absent from the Scribe service."""

import asyncio
import base64
import hashlib
import threading
from collections.abc import Mapping
from typing import Literal

from galadril_inference.models.embedding.observation import observed_encoder
from galadril_pipeline.embedding_profiles import Encoder
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

from galadril_scribe.model_residency import ModelResidency
from galadril_scribe.retrieval_contracts import (
    EmbeddedTexts,
    Embedder,
    EmbedTexts,
)
from galadril_scribe.retrieval_models import run_owned_native

_TASK = "Given a question, retrieve passages that contain evidence answering the question."


class _Embedding(BaseModel):
    model_config = ConfigDict(extra="ignore")
    embedding: tuple[FiniteFloat, ...] = Field(min_length=1, max_length=4096)
    profile_id: str = Field(pattern=r"^[a-f0-9]{64}$")


class _Scores(BaseModel):
    model_config = ConfigDict(extra="ignore")
    scores: tuple[FiniteFloat, ...] = Field(max_length=32)


class ProfiledEmbeddings:
    """Route by an operator-configured execution ID without fallback on misses."""

    __slots__ = ("_legacy", "_encoders")

    def __init__(
        self, legacy: Embedder, encoders: Mapping[str, Embedder]
    ) -> None:
        self._legacy = legacy
        self._encoders = dict(encoders)

    async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
        """Reserve the legacy document adapter for unpinned operations."""
        if request.execution_id is None:
            return await self._legacy.embed(request)
        adapter = self._encoders.get(request.execution_id)
        if adapter is None:
            raise ValueError("Embedding execution unavailable")
        return await adapter.embed(request)


class LocalEmbeddings:
    __slots__ = ("path", "_model", "_residency")

    def __init__(
        self,
        path: str,
        *,
        compute_type: Literal["bf16", "int8"] = "bf16",
        dimensions: int = 1024,
        instruction: str | None = None,
        residency: ModelResidency | None = None,
    ) -> None:
        from galadril_inference.models.embedding.qwen_vl import (
            Qwen3VLEmbeddingModel,
        )

        self.path = path
        self._model = Qwen3VLEmbeddingModel(
            compute_type=compute_type,
            dimensions=dimensions,
            instruction=instruction,
        )
        self._residency = residency or ModelResidency()

    def _embed(self, request: EmbedTexts) -> EmbeddedTexts:
        try:
            images = tuple(
                base64.b64decode(image, validate=True)
                if image is not None
                else None
                for image in request.images
            )
        except ValueError:
            raise ValueError("Invalid visual embedding encoding") from None

        observed: Encoder | None = None
        vectors: list[tuple[float, ...]] = []
        for text, image in zip(
            request.texts, images or (None,) * len(request.texts), strict=True
        ):
            with self._residency.use(
                self, self._model.cleanup, interactive=request.query
            ):
                self._model.load(self.path)
                if request.execution_id is not None:
                    observed = observed_encoder(self._model.observation)
                    if observed.execution_id != request.execution_id:
                        raise ValueError("Loaded embedding execution mismatch")
                vectors.append(
                    self._model.embed(text, query=request.query, image=image)
                )
                if (
                    observed is not None
                    and observed_encoder(self._model.observation) != observed
                ):
                    raise ValueError("Embedding execution changed")
        return EmbeddedTexts(
            profile_id=self._model.profile_id
            if observed is None
            else observed.execution_id,
            encoder=observed,
            vectors=tuple(vectors),
        )

    async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
        return await run_owned_native(lambda: self._embed(request))


class LegacyTextEmbeddings:
    """Reproduce historical cached benchmarks without mixing vector spaces."""

    __slots__ = ("path", "_model", "_lock")

    def __init__(self, path: str) -> None:
        from galadril_inference.models.embedding.qwen3 import (
            Qwen3EmbeddingModel,
        )

        self.path = path
        self._model = Qwen3EmbeddingModel()
        self._lock = threading.Lock()

    def _embed(self, request: EmbedTexts) -> EmbeddedTexts:
        from galadril_inference.common.types import PredictionRequest

        if any(request.images):
            raise ValueError("Historical text profiles do not support images")
        with self._lock:
            self._model.load(
                self.path,
                model_tier="0.6b",
                compute_type="q8_0",
                n_gpu_layers=0,
                n_ctx=8192,
            )
            results = tuple(
                _Embedding.model_validate(
                    self._model.predict(
                        PredictionRequest(
                            model_name="qwen_embedding",
                            features={
                                "text": text,
                                "task": _TASK if request.query else None,
                                "dimensions": 1024,
                            },
                        )
                    ).prediction
                )
                for text in request.texts
            )
            profile = hashlib.sha256(
                f"document-v1:{results[0].profile_id}:{_TASK}".encode()
            ).hexdigest()
            if any(
                item.profile_id != results[0].profile_id for item in results
            ):
                raise ValueError("Embedding profile changed")
            return EmbeddedTexts(
                profile_id=profile,
                vectors=tuple(item.embedding for item in results),
            )

    async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
        return await run_owned_native(lambda: self._embed(request))


class LocalReranker:
    __slots__ = ("path", "_model", "_residency", "_name")

    def __init__(
        self,
        path: str,
        *,
        backend: Literal["bge", "qwen"] = "bge",
        residency: ModelResidency | None = None,
    ) -> None:
        from galadril_inference.models.qwen_reranking import QwenRerankerModel
        from galadril_inference.models.reranking import BgeRerankerModel

        self.path = path
        self._name = (
            "qwen3_reranker" if backend == "qwen" else "bge_reranker_v2_m3"
        )
        self._model = (
            QwenRerankerModel() if backend == "qwen" else BgeRerankerModel()
        )
        self._residency = residency or ModelResidency()

    @property
    def profile_id(self) -> str:
        return self._model.profile_id

    def _scores(
        self, query: str, documents: tuple[str, ...]
    ) -> tuple[float, ...]:
        from galadril_inference.common.types import PredictionRequest

        with self._residency.use(self, self._model.cleanup, interactive=True):
            self._model.load(self.path)
            return tuple(
                _Scores.model_validate(
                    self._model.predict(
                        PredictionRequest(
                            model_name=self._name,
                            features={"query": query, "documents": documents},
                        )
                    ).prediction
                ).scores
            )

    async def scores(
        self, query: str, documents: tuple[str, ...]
    ) -> tuple[float, ...]:
        return await asyncio.to_thread(self._scores, query, documents)
