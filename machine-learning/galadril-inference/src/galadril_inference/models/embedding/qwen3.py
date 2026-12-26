"""Text retrieval profiles explicitly separate trained last-token and late-mean pooling."""

from __future__ import annotations

import hashlib
import threading
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

import numpy as np
from pydantic import BaseModel as Payload
from pydantic import (
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    ValidationError,
)
from structlog.stdlib import get_logger

from galadril_inference.common.exceptions import (
    ModelLoadError,
    SchemaValidationError,
)
from galadril_inference.common.types import (
    ModelMeta,
    ModelSchema,
    PredictionRequest,
    PredictionResult,
)
from galadril_inference.models.base import BaseModel, validate_model_schema

logger = get_logger(__name__)
_MODEL_NAME = "qwen_embedding"
_MODEL_VERSION = "3.1.0"
_MAX_TEXT_BYTES = 131_072
_MAX_CONTEXTUAL_VALUES = 2_097_152
_DIMENSIONS = {"0.6b": 1024, "4b": 2560, "8b": 4096}
_TIERS = {"0.6b": "0.6B", "4b": "4B", "8b": "8B"}
_REVISIONS = {
    "batiai/Qwen3-Embedding-0.6B-GGUF": "d84b43e69be2a7f360b062b454f313783d8a8e36",
    "batiai/Qwen3-Embedding-4B-GGUF": "e2cc8e510afaa9120246351d7d2956722d270ff7",
    "Qwen/Qwen3-Embedding-0.6B-GGUF": "370f27d7550e0def9b39c1f16d3fbaa13aa67728",
    "Qwen/Qwen3-Embedding-4B-GGUF": "f4602530db1d980e16da9d7d3a70294cf5c190be",
    "Qwen/Qwen3-Embedding-8B-GGUF": "69d0e58a13e463cd99a9b83e3f5fee7c10265fab",
}


class EmbeddingContext(Protocol):
    """Native operations that require exclusive access to the context."""

    def tokenize(
        self, text: bytes, *, add_bos: bool = True, special: bool = False
    ) -> list[int]: ...
    def detokenize(self, tokens: list[int]) -> bytes: ...
    def embed(
        self,
        text: str | list[str],
        /,
        *,
        normalize: bool = False,
        truncate: bool = True,
    ) -> object: ...
    def close(self) -> None: ...


class Features(Payload):
    model_config = ConfigDict(extra="forbid", frozen=True)
    text: StrictStr = Field(min_length=1, max_length=_MAX_TEXT_BYTES)
    task: StrictStr | None = Field(default=None, min_length=1, max_length=512)
    dimensions: StrictInt | None = Field(default=None, ge=1, le=4096)
    token_spans: tuple[tuple[StrictInt, StrictInt], ...] = Field(
        default=(), max_length=128
    )


class _EmbeddingMode(StrEnum):
    POOLED = "pooled"
    TOKENS = "tokens"


@dataclass(frozen=True, slots=True)
class _LoadConfiguration:
    artifact_path: Path
    model_tier: str
    compute_type: str
    gpu_layers: int
    context_tokens: int
    mode: _EmbeddingMode
    local_snapshot: bool = False
    threads: int | None = None


@dataclass(frozen=True, slots=True)
class _LoadedEmbedding:
    """Keep the native context and its retrieval profile in one generation."""

    context: EmbeddingContext
    configuration: _LoadConfiguration
    weights_sha256: str


class Qwen3EmbeddingModel(BaseModel):
    """The default profile retains Qwen's trained last-token retrieval contract."""

    __slots__ = ("_loaded", "_lock")

    def __init__(self) -> None:
        self._loaded: _LoadedEmbedding | None = None
        self._lock = threading.Lock()

    def meta(self) -> ModelMeta:
        loaded = self._loaded
        mode = loaded.configuration.mode if loaded else _EmbeddingMode.POOLED

        return ModelMeta(
            name=_MODEL_NAME,
            version=_MODEL_VERSION,
            description="Qwen3 text embeddings with explicit pooled or contextual-token profiles.",
            tags={
                "domain": "nlp",
                "backend": "llama.cpp",
                "framework": "gguf",
                "pooling": mode.value,
            },
        )

    @staticmethod
    def artifact(model_tier: str, compute_type: str) -> tuple[str, str]:
        tier = _TIERS.get(model_tier.lower())
        if tier is None or compute_type.lower() not in {"q6_k", "int6", "q8_0"}:
            raise ModelLoadError(
                _MODEL_NAME, "Unsupported embedding tier or quantization"
            )
        suffix = "Q6_K" if compute_type.lower() in {"q6_k", "int6"} else "Q8_0"
        owner = (
            "batiai"
            if model_tier.lower() in {"0.6b", "4b"} and suffix == "Q6_K"
            else "Qwen"
        )
        return (
            f"{owner}/Qwen3-Embedding-{tier}-GGUF",
            f"Qwen3-Embedding-{tier}-{suffix}.gguf",
        )

    def load(
        self,
        artifact_path: str,
        model_tier: str = "0.6b",
        compute_type: str = "q6_k",
        n_gpu_layers: int = -1,
        n_ctx: int = 32768,
        embedding_mode: str = "pooled",
        *,
        local_snapshot: bool = False,
        threads: int | None = None,
    ) -> None:
        """Publish a complete replacement before retiring the previous context.

        Threads bounds both decoding and batch work. None preserves native defaults.
        Concurrent predictions retain exclusive native access until they finish.
        A failed download or model construction leaves the old generation ready.
        A native retirement failure is logged while the replacement stays ready.
        """
        try:
            mode = _EmbeddingMode(embedding_mode)
        except ValueError:
            raise ModelLoadError(
                _MODEL_NAME, "Invalid embedding pooling mode"
            ) from None
        if not 1 <= n_ctx <= 32768:
            raise ModelLoadError(_MODEL_NAME, "Invalid embedding context size")

        if threads is not None and (
            type(threads) is not int or not 1 <= threads < 2**31
        ):
            raise ModelLoadError(_MODEL_NAME, "Invalid embedding thread count")

        configuration = _LoadConfiguration(
            Path(artifact_path).resolve(),
            model_tier.lower(),
            compute_type.lower(),
            n_gpu_layers,
            n_ctx,
            mode,
            local_snapshot,
            threads,
        )

        with self._lock:
            previous = self._loaded
            if previous is not None and previous.configuration == configuration:
                return
            self._loaded = self._open(configuration)

            if previous is not None:
                try:
                    previous.context.close()
                except (OSError, RuntimeError) as error:
                    logger.error(
                        "embedding.retirement.failed",
                        error_type=type(error).__name__,
                    )

        logger.info(
            "embedding.loaded",
            tier=configuration.model_tier,
            pooling=mode.value,
            context_tokens=n_ctx,
        )

    def _open(self, configuration: _LoadConfiguration) -> _LoadedEmbedding:
        repo, filename = self.artifact(
            configuration.model_tier, configuration.compute_type
        )
        try:
            from llama_cpp import Llama

            model_path = (
                str(configuration.artifact_path / filename)
                if configuration.local_snapshot
                else self._download_artifact(
                    configuration.artifact_path, repo, filename
                )
            )
            with Path(model_path).open("rb") as source:
                checksum = hashlib.file_digest(source, "sha256").hexdigest()

            n_ctx = configuration.context_tokens
            pooled = configuration.mode is _EmbeddingMode.POOLED
            context = Llama(
                model_path=model_path,
                embedding=True,
                n_ctx=n_ctx,
                n_batch=n_ctx,
                n_threads=configuration.threads,
                n_threads_batch=configuration.threads,
                n_ubatch=n_ctx if pooled else min(512, n_ctx),
                n_gpu_layers=configuration.gpu_layers,
                pooling_type=3 if pooled else 0,
                verbose=False,
            )
        except (ImportError, OSError, RuntimeError, ValueError) as error:
            logger.error(
                "embedding.load.failed", error_type=type(error).__name__
            )
            raise ModelLoadError(
                _MODEL_NAME, "Embedding runtime unavailable"
            ) from None

        return _LoadedEmbedding(context, configuration, checksum)

    @staticmethod
    def _download_artifact(directory: Path, repo: str, filename: str) -> str:
        from huggingface_hub import hf_hub_download

        directory.mkdir(parents=True, exist_ok=True)
        return hf_hub_download(
            repo_id=repo,
            filename=filename,
            local_dir=str(directory),
            revision=_REVISIONS[repo],
        )

    def download(
        self,
        target_path: str,
        model_tier: str = "0.6b",
        compute_type: str = "q6_k",
    ) -> None:
        repo, filename = self.artifact(model_tier, compute_type)
        try:
            self._download_artifact(Path(target_path), repo, filename)
        except (ImportError, OSError, RuntimeError, ValueError) as error:
            logger.error(
                "embedding.download.failed", error_type=type(error).__name__
            )
            raise ModelLoadError(
                _MODEL_NAME, "Embedding artifact unavailable"
            ) from None

    def cleanup(self) -> None:
        """Revoke native access even if the native close operation fails."""
        with self._lock:
            loaded = self._loaded
            self._loaded = None
            if loaded is not None:
                loaded.context.close()

    def pooled_batch(
        self, texts: tuple[str, ...], *, dimensions: int, instruction: str
    ) -> tuple[tuple[tuple[float, ...], ...], int]:
        """Run one ordered llama.cpp batch and return normalized vectors with token usage."""
        if not 1 <= len(texts) <= 32 or len(instruction) > 512:
            raise ValueError("Invalid retrieval batch")
        with self._lock:
            loaded = self._loaded
            if (
                loaded is None
                or loaded.configuration.mode is not _EmbeddingMode.POOLED
                or not 1
                <= dimensions
                <= _DIMENSIONS[loaded.configuration.model_tier]
            ):
                raise ValueError("Invalid pooled embedding configuration")
            inputs: list[str] = []
            total = 0
            for text in texts:
                if not text.strip() or len(text.encode()) > _MAX_TEXT_BYTES:
                    raise ValueError("Invalid retrieval text")
                value = (
                    f"Instruct: {instruction}\nQuery: {text}"
                    if instruction
                    else text
                )
                count = len(loaded.context.tokenize(value.encode()))
                if not 1 <= count <= loaded.configuration.context_tokens:
                    raise ValueError("Invalid embedding context length")
                total += count
                inputs.append(value)
            output = loaded.context.embed(
                inputs, normalize=False, truncate=False
            )
            matrix = np.asarray(output, dtype=np.float32, copy=True)
        if (
            matrix.ndim != 2
            or matrix.shape[0] != len(inputs)
            or matrix.shape[1] < dimensions
        ):
            raise ValueError("Invalid retrieval matrix")
        vectors: list[tuple[float, ...]] = []
        for index in range(len(inputs)):
            vector = self._normalize(matrix[index, :dimensions])
            vectors.append(tuple(vector.item(i) for i in range(dimensions)))
        return tuple(vectors), total

    def token_byte_offsets(self, text: str) -> tuple[int, ...]:
        """Return the UTF-8 byte offset after each contextual document token.

        Offsets begin at zero, retain zero-width tokens such as BOS, and use
        the same unprefixed native tokenization and budgets as contextual
        prediction. Token boundaries may fall inside a UTF-8 code point.
        """
        if len(text) > _MAX_TEXT_BYTES or not text.strip():
            raise SchemaValidationError(_MODEL_NAME, ["Invalid text"])
        raw_text = text.encode("utf-8")
        if len(raw_text) > _MAX_TEXT_BYTES:
            raise SchemaValidationError(_MODEL_NAME, ["Invalid text"])

        with self._lock:
            loaded = self._loaded
            if loaded is None:
                raise ModelLoadError(
                    _MODEL_NAME, "Embedding context is uninitialized"
                )
            configuration = loaded.configuration
            if configuration.mode is not _EmbeddingMode.TOKENS:
                raise SchemaValidationError(
                    _MODEL_NAME,
                    ["Offsets require a contextual-token document profile"],
                )
            tokens = loaded.context.tokenize(raw_text)
            if len(tokens) > min(
                configuration.context_tokens,
                _MAX_CONTEXTUAL_VALUES // _DIMENSIONS[configuration.model_tier],
            ):
                raise SchemaValidationError(
                    _MODEL_NAME,
                    [
                        "Embedding exceeds the context or token-output memory budget"
                    ],
                )

            return self._byte_offsets(loaded.context, tokens, raw_text)

    @staticmethod
    def _byte_offsets(
        context: EmbeddingContext, tokens: list[int], raw_text: bytes
    ) -> tuple[int, ...]:
        offsets = [0]
        for end in range(1, len(tokens) + 1):
            # Decode prefixes because native detokenization handles BOS using
            # the preceding context, including its effect on leading spaces.
            decoded = context.detokenize(tokens[:end])
            if len(decoded) < offsets[-1] or not raw_text.startswith(decoded):
                raise SchemaValidationError(
                    _MODEL_NAME,
                    ["Token offsets do not align with the source bytes"],
                )
            offsets.append(len(decoded))

        if offsets[-1] != len(raw_text):
            raise SchemaValidationError(
                _MODEL_NAME, ["Token offsets do not cover the source bytes"]
            )
        return tuple(offsets)

    def predict(self, request: PredictionRequest) -> PredictionResult:
        """Read native output under exclusive access and publish owned vectors.

        The native context may be replaced as soon as its outputs have been
        copied. Pooling and normalization run independently of native access.
        """
        try:
            features = Features.model_validate(request.features)
        except ValidationError:
            raise SchemaValidationError(
                _MODEL_NAME, ["Invalid text retrieval features"]
            ) from None

        raw_text = features.text.encode()
        if not features.text.strip() or len(raw_text) > _MAX_TEXT_BYTES:
            raise SchemaValidationError(_MODEL_NAME, ["Invalid text"])

        text = (
            f"Instruct: {features.task}\nQuery: {features.text}"
            if features.task
            else features.text
        )
        with self._lock:
            loaded = self._loaded
            if loaded is None:
                raise ModelLoadError(
                    _MODEL_NAME, "Embedding context is uninitialized"
                )
            configuration = loaded.configuration
            native_dimensions = _DIMENSIONS[configuration.model_tier]
            dimensions = features.dimensions or native_dimensions
            if dimensions > native_dimensions:
                raise SchemaValidationError(
                    _MODEL_NAME, ["Invalid output dimensions"]
                )
            contextual = configuration.mode is _EmbeddingMode.TOKENS
            if features.token_spans and (
                not contextual or features.task is not None
            ):
                raise SchemaValidationError(
                    _MODEL_NAME,
                    [
                        "Token spans require an unprefixed contextual-token document profile"
                    ],
                )

            token_count = len(
                loaded.context.tokenize(
                    text.encode() if features.task else raw_text
                )
            )
            if token_count > configuration.context_tokens or (
                contextual
                and token_count * native_dimensions > _MAX_CONTEXTUAL_VALUES
            ):
                raise SchemaValidationError(
                    _MODEL_NAME,
                    [
                        "Embedding exceeds the context or token-output memory budget"
                    ],
                )
            spans = features.token_spans or ((0, token_count),)
            if any(not 0 <= start < end <= token_count for start, end in spans):
                raise SchemaValidationError(
                    _MODEL_NAME, ["Invalid contextual token span"]
                )
            try:
                native = loaded.context.embed(
                    text, normalize=False, truncate=False
                )
                # A native runtime can reuse its output buffer after unlocking.
                vectors = np.asarray(native, dtype=np.float32, copy=True)
            except (ValueError, RuntimeError, TypeError) as error:
                logger.warning(
                    "embedding.inference.failed",
                    error_type=type(error).__name__,
                )
                raise SchemaValidationError(
                    _MODEL_NAME, ["Invalid native embedding output"]
                ) from None

        pooling = "late-mean" if contextual else "last"
        profile = hashlib.sha256(
            f"qwen3:{configuration.model_tier}:{configuration.compute_type}:{loaded.weights_sha256}:{pooling}:{dimensions}:query-instruct-v1:l2".encode()
        ).hexdigest()
        prediction: dict[str, object] = {
            "dimension": dimensions,
            "pooling": pooling,
            "profile_id": profile,
        }

        if contextual:
            embeddings = self._pool_contextual(
                vectors, token_count, dimensions, spans
            )
            if features.token_spans:
                prediction["embeddings"] = embeddings
                prediction["token_spans"] = [list(span) for span in spans]
            else:
                (prediction["embedding"],) = embeddings
        else:
            if vectors.ndim != 1 or vectors.shape[0] < dimensions:
                raise SchemaValidationError(
                    _MODEL_NAME, ["Invalid pooled embedding shape"]
                )
            prediction["embedding"] = self._normalize(
                vectors[:dimensions]
            ).tolist()

        return PredictionResult(
            model_name=_MODEL_NAME,
            model_version=_MODEL_VERSION,
            prediction=prediction,
            confidence=1.0,
        )

    @staticmethod
    def _pool_contextual(
        vectors: np.ndarray[tuple[int, ...], np.dtype[np.float32]],
        token_count: int,
        dimensions: int,
        spans: tuple[tuple[int, int], ...],
    ) -> list[list[float]]:
        """Pool requested token ranges against the admitted tokenizer result."""
        if (
            vectors.ndim != 2
            or vectors.shape[0] != token_count
            or vectors.shape[1] < dimensions
            or not np.isfinite(vectors).all()
        ):
            raise SchemaValidationError(
                _MODEL_NAME, ["Invalid contextual token matrix"]
            )

        return [
            Qwen3EmbeddingModel._normalize(
                vectors[start:end, :dimensions].mean(axis=0)
            ).tolist()
            for start, end in spans
        ]

    @staticmethod
    def _normalize(
        vector: np.ndarray[tuple[int, ...], np.dtype[np.float32]],
    ) -> np.ndarray[tuple[int, ...], np.dtype[np.float32]]:
        norm = float(np.linalg.norm(vector))
        if (
            not np.isfinite(vector).all()
            or not np.isfinite(norm)
            or norm <= 1e-9
        ):
            raise SchemaValidationError(
                _MODEL_NAME, ["Embedding must be finite and nonzero"]
            )
        vector /= norm
        return vector

    def input_schema(self) -> ModelSchema:
        return validate_model_schema(Features.model_json_schema())

    def output_schema(self) -> ModelSchema:
        return {
            "type": "object",
            "properties": {
                "embedding": {"type": "array", "items": {"type": "number"}},
                "embeddings": {
                    "type": "array",
                    "items": {"type": "array", "items": {"type": "number"}},
                },
                "token_spans": {
                    "type": "array",
                    "items": {"type": "array", "items": {"type": "integer"}},
                },
                "dimension": {"type": "integer"},
                "pooling": {"type": "string"},
                "profile_id": {"type": "string"},
            },
            "required": ["dimension", "pooling", "profile_id"],
            "oneOf": [
                {"required": ["embedding"]},
                {"required": ["embeddings", "token_spans"]},
            ],
        }
