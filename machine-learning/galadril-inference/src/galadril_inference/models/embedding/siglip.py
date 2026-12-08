"""SigLIP 2 image and text embedding model for vector search."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum, unique
from pathlib import Path
from typing import Annotated, Protocol, TypedDict, TypeIs, runtime_checkable

import numpy as np
from numpy.typing import NDArray
from pydantic import Field, TypeAdapter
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
from galadril_inference.models.base import BaseModel
from galadril_inference.models.runtime import (
    OnnxSession,
    create_session,
    run_tensors,
)

logger = get_logger(__name__)

_MODEL_NAME = "siglip2"
_MODEL_VERSION = "2.1.0"
_ONNX_REPO = "onnx-community/siglip2-base-patch16-384-ONNX"
_DEFAULT_TEXT_WIDTH = 64
type _Embedding = np.ndarray[tuple[int], np.dtype[np.float32]]


def _is_embedding(embedding: NDArray[np.float32]) -> TypeIs[_Embedding]:
    return embedding.ndim == 1


def _is_image(value: object) -> TypeIs[NDArray[np.generic]]:
    return isinstance(value, np.ndarray)


@unique
class SigLIPAction(StrEnum):
    """Supported inference actions for the SigLIP model."""

    EMBED_IMAGE = "embed_image"
    EMBED_TEXT = "embed_text"


class _TextConfig(TypedDict, total=False):
    max_position_embeddings: Annotated[int, Field(gt=0)]


class _EncoderConfig(TypedDict, total=False):
    text_config: _TextConfig


_ENCODER_CONFIG = TypeAdapter(_EncoderConfig)


class _SessionFactory(Protocol):
    def __call__(self, model_path: Path, /, *, device: str) -> object: ...


class _ProcessorFactory(Protocol):
    def from_pretrained(
        self, path: str, /, *, local_files_only: bool
    ) -> object: ...


@runtime_checkable
class _Processor(Protocol):
    def __call__(
        self,
        *,
        images: Sequence[NDArray[np.generic]] | None = None,
        text: Sequence[str] | None = None,
        padding: str | None = None,
        max_length: int | None = None,
        truncation: bool = False,
        return_tensors: str,
    ) -> Mapping[str, NDArray[np.generic]]: ...


@dataclass(frozen=True, slots=True)
class _LoadedEncoders:
    """Publish one compatible processor and encoder pair as a unit."""

    image: OnnxSession
    text: OnnxSession
    processor: _Processor
    text_width: int


def _text_width(root: Path, session: OnnxSession) -> int:
    """Use a static input width, then the position table size for dynamic exports."""
    for tensor in session.get_inputs():
        if tensor.name == "input_ids" and tensor.shape is not None:
            match tuple(tensor.shape):
                case (_, int(width)) if width > 0:
                    return width
                case _:
                    pass

    config_path = root / "config.json"
    if config_path.is_file():
        config = _ENCODER_CONFIG.validate_json(
            config_path.read_bytes(), strict=True
        )
        if width := config.get("text_config", {}).get(
            "max_position_embeddings"
        ):
            return width

    return _DEFAULT_TEXT_WIDTH


def _open_encoders(
    root: Path,
    suffix: str,
    device: str,
    processor_factory: _ProcessorFactory,
    session_factory: _SessionFactory,
) -> _LoadedEncoders:
    """Require a complete local artifact before allocating native sessions."""
    image_path = root / "onnx" / f"vision_model{suffix}.onnx"
    text_path = root / "onnx" / f"text_model{suffix}.onnx"
    if not image_path.is_file() or not text_path.is_file():
        raise FileNotFoundError("SigLIP2 ONNX encoder artifacts are missing.")

    processor = processor_factory.from_pretrained(
        str(root), local_files_only=True
    )
    image = session_factory(image_path, device=device)
    text = session_factory(text_path, device=device)
    if not isinstance(processor, _Processor):
        raise TypeError("SigLIP preprocessing requires a callable.")
    if not isinstance(image, OnnxSession) or not isinstance(text, OnnxSession):
        raise TypeError("SigLIP requires two ONNX encoder sessions.")

    return _LoadedEncoders(image, text, processor, _text_width(root, text))


class SigLIPModel(BaseModel):
    """Google SigLIP 2 model for multimodal feature extraction."""

    def __init__(self) -> None:
        self._loaded: _LoadedEncoders | None = None

    def meta(self) -> ModelMeta:
        return ModelMeta(
            name=_MODEL_NAME,
            version=_MODEL_VERSION,
            description="Extracts normalized image and text embeddings using quantized SigLIP2 ONNX encoders.",
            tags={
                "domain": "multimodal",
                "backend": "onnxruntime",
                "framework": "onnx",
            },
        )

    def load(
        self,
        artifact_path: str,
        compute_type: str = "int8",
        device: str = "auto",
    ) -> None:
        """Replace the ready encoder pair only after both sessions open."""
        try:
            from transformers import AutoProcessor
        except ImportError as exc:
            raise ModelLoadError(
                _MODEL_NAME,
                "transformers is required for SigLIP preprocessing.",
            ) from exc

        try:
            suffix = self._compute_suffix(compute_type)
            candidate = _open_encoders(
                Path(artifact_path),
                suffix,
                device,
                AutoProcessor,
                create_session,
            )
            image_providers = candidate.image.get_providers()
            text_providers = candidate.text.get_providers()
        except Exception as exc:
            raise ModelLoadError(_MODEL_NAME, str(exc)) from exc

        self._loaded = candidate
        logger.info(
            "model_loaded",
            model_name=_MODEL_NAME,
            compute_type=compute_type,
            image_providers=image_providers,
            text_providers=text_providers,
        )

    def download(self, target_path: str, compute_type: str = "int8") -> None:
        """Download only the selected SigLIP2 ONNX encoders and processors."""
        try:
            from huggingface_hub import snapshot_download
        except ImportError as exc:
            raise ModelLoadError(
                _MODEL_NAME,
                "huggingface_hub is not installed.",
            ) from exc

        try:
            Path(target_path).mkdir(parents=True, exist_ok=True)
            suffix = self._compute_suffix(compute_type)
            snapshot_download(
                repo_id=_ONNX_REPO,
                local_dir=target_path,
                allow_patterns=[
                    "*.json",
                    "tokenizer.model",
                    f"onnx/text_model{suffix}.onnx",
                    f"onnx/vision_model{suffix}.onnx",
                ],
            )
        except Exception as exc:
            raise ModelLoadError(_MODEL_NAME, str(exc)) from exc

    def cleanup(self) -> None:
        """Release the active pair once in-flight predictions drop their borrow."""
        self._loaded = None
        logger.info("model_cleaned_up", model_name=_MODEL_NAME)

    def predict(self, request: PredictionRequest) -> PredictionResult:
        """Dispatch to the appropriate action handler."""
        loaded = self._ready_encoders()
        action = self._extract_action(request)

        match action:
            case SigLIPAction.EMBED_IMAGE:
                return self._predict_embed_image(request, loaded)
            case SigLIPAction.EMBED_TEXT:
                return self._predict_embed_text(request, loaded)

    def _predict_embed_image(
        self, request: PredictionRequest, loaded: _LoadedEncoders
    ) -> PredictionResult:
        image = self._extract_image(request, key="image")

        try:
            inputs = loaded.processor(images=[image], return_tensors="np")
            image_features = self._run_encoder(
                loaded.image,
                inputs,
                preferred_outputs=("image_embeds", "pooler_output"),
            )
            embedding_list = self._normalize(image_features).tolist()

            return PredictionResult(
                model_name=_MODEL_NAME,
                model_version=_MODEL_VERSION,
                prediction={
                    "embedding": embedding_list,
                    "embedding_dim": len(embedding_list),
                    "type": "image",
                },
                confidence=1.0,
            )
        except Exception as exc:
            raise RuntimeError(f"SigLIP image inference failed: {exc}") from exc

    def _predict_embed_text(
        self, request: PredictionRequest, loaded: _LoadedEncoders
    ) -> PredictionResult:
        text = request.features.get("text")
        if not text or not isinstance(text, str):
            raise SchemaValidationError(
                _MODEL_NAME, ["Feature 'text' must be a non-empty string."]
            )

        try:
            inputs = loaded.processor(
                text=[text],
                padding="max_length",
                max_length=loaded.text_width,
                truncation=True,
                return_tensors="np",
            )
            text_features = self._run_encoder(
                loaded.text,
                inputs,
                preferred_outputs=("text_embeds", "pooler_output"),
            )
            embedding_list = self._normalize(text_features).tolist()

            return PredictionResult(
                model_name=_MODEL_NAME,
                model_version=_MODEL_VERSION,
                prediction={
                    "embedding": embedding_list,
                    "embedding_dim": len(embedding_list),
                    "type": "text",
                },
                confidence=1.0,
            )
        except Exception as exc:
            raise RuntimeError(f"SigLIP text inference failed: {exc}") from exc

    def input_schema(self) -> ModelSchema:
        return {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [a.value for a in SigLIPAction],
                },
                "image": {
                    "type": "ndarray",
                    "description": "RGB image as a numpy array. Required if action is embed_image.",
                },
                "text": {
                    "type": "string",
                    "description": "Text to embed. Required if action is embed_text.",
                },
            },
        }

    def output_schema(self) -> ModelSchema:
        return {
            "type": "object",
            "properties": {
                "embedding": {
                    "type": "array",
                    "items": {"type": "number"},
                },
                "embedding_dim": {"type": "integer"},
                "type": {"type": "string"},
            },
        }

    def _ready_encoders(self) -> _LoadedEncoders:
        loaded = self._loaded
        if loaded is None:
            raise ModelLoadError(_MODEL_NAME, "Model is not loaded.")
        return loaded

    @staticmethod
    def _compute_suffix(compute_type: str) -> str:
        """Map a public precision name to the ONNX Community artifact suffix."""
        normalized = compute_type.lower()
        suffixes = {
            "float32": "",
            "fp32": "",
            "float16": "_fp16",
            "fp16": "_fp16",
            "int8": "_int8",
            "uint8": "_uint8",
            "q4": "_q4",
            "int4": "_q4",
            "q4f16": "_q4f16",
        }
        try:
            return suffixes[normalized]
        except KeyError as exc:
            raise ValueError(
                f"Unsupported SigLIP compute type '{compute_type}'."
            ) from exc

    @staticmethod
    def _run_encoder(
        session: OnnxSession,
        values: Mapping[str, NDArray[np.generic]],
        *,
        preferred_outputs: tuple[str, ...],
    ) -> _Embedding:
        """Run an encoder with contiguous inputs and select its pooled output."""
        input_names = {value.name for value in session.get_inputs()}
        feeds = {
            key: np.ascontiguousarray(value)
            for key, value in values.items()
            if key in input_names
        }
        output_meta = session.get_outputs()
        outputs = run_tensors(session, feeds)
        by_name = {
            meta.name: value
            for meta, value in zip(output_meta, outputs, strict=True)
        }
        selected = next(
            (by_name[name] for name in preferred_outputs if name in by_name),
            outputs[-1],
        )
        embedding = np.asarray(selected, dtype=np.float32)
        if embedding.ndim == 2 and embedding.shape[0] == 1:
            embedding = embedding.squeeze(axis=0)
        if _is_embedding(embedding):
            return embedding
        raise RuntimeError(
            f"Unexpected SigLIP embedding output shape: {embedding.shape}."
        )

    @staticmethod
    def _normalize[Shape: tuple[int, ...]](
        embedding: np.ndarray[Shape, np.dtype[np.float32]],
    ) -> np.ndarray[Shape, np.dtype[np.float32]]:
        """Normalize an embedding in place when its norm is non-zero."""
        norm = float(np.linalg.norm(embedding))
        if norm > 1e-12:
            embedding /= norm
        return embedding

    @staticmethod
    def _extract_action(request: PredictionRequest) -> SigLIPAction:
        raw_action = request.features.get("action")
        if raw_action is None:
            raise SchemaValidationError(
                _MODEL_NAME, ["Missing required feature: 'action'."]
            )
        try:
            return SigLIPAction(raw_action)
        except ValueError as exc:
            raise SchemaValidationError(
                _MODEL_NAME, [f"Invalid action '{raw_action}'."]
            ) from exc

    @staticmethod
    def _extract_image(
        request: PredictionRequest, *, key: str
    ) -> NDArray[np.generic]:
        image = request.features.get(key)
        if image is None:
            raise SchemaValidationError(
                _MODEL_NAME, [f"Missing required feature: '{key}'."]
            )
        if not _is_image(image):
            raise SchemaValidationError(
                _MODEL_NAME, ["Image must be a numpy array."]
            )
        return image
