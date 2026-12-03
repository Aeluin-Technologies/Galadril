"""OwlV2 model for zero-shot object detection."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Protocol,
    TypedDict,
    TypeGuard,
    cast,
    runtime_checkable,
)

import numpy as np
from numpy.typing import NDArray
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

if TYPE_CHECKING:
    from PIL.Image import Image as PillowImage

type _Array = np.ndarray[tuple[int, ...], np.dtype[np.generic]]
type _OnnxFloat = np.float16 | np.float32 | np.float64
type _ScoreVector = np.ndarray[tuple[int], np.dtype[_OnnxFloat]]
type _ClassVector = np.ndarray[tuple[int], np.dtype[np.intp]]
type _BoxMatrix = np.ndarray[tuple[int, int], np.dtype[np.float32]]
type _BoxVector = np.ndarray[tuple[int], np.dtype[np.float32]]

logger = get_logger(__name__)

_MODEL_NAME = "owlv2"
_MODEL_VERSION = "1.1.0"
_ONNX_REPO = "onnx-community/owlv2-base-patch16-ensemble-ONNX"


@runtime_checkable
class _ProcessorLoader(Protocol):
    def from_pretrained(
        self, path: str, *, local_files_only: bool
    ) -> object: ...


@runtime_checkable
class _Processor(Protocol):
    def __call__(
        self,
        *,
        text: list[list[str]],
        images: PillowImage,
        return_tensors: str,
    ) -> object: ...


@dataclass(frozen=True, slots=True)
class _Runtime:
    processor: _Processor
    session: OnnxSession


class _Detection(TypedDict):
    score: float
    box: list[float]
    mask: None


class _Concept(TypedDict):
    count: int
    instances: list[_Detection]


def _is_mapping(value: object) -> TypeGuard[Mapping[object, object]]:
    return isinstance(value, Mapping)


def _load_processor(loader: object, path: Path) -> _Processor:
    if not isinstance(loader, _ProcessorLoader):
        raise TypeError(
            "Transformers does not provide an OwlV2 processor loader."
        )
    processor = loader.from_pretrained(str(path), local_files_only=True)
    if not isinstance(processor, _Processor):
        raise TypeError(
            "Transformers returned an incompatible OwlV2 processor."
        )
    return processor


class OwlV2Model(BaseModel):
    """OwlV2 for zero-shot detection."""

    def __init__(self) -> None:
        """Initialize the OwlV2 wrapper."""
        self._runtime: _Runtime | None = None

    def meta(self) -> ModelMeta:
        """Return the immutable identity of this model."""
        return ModelMeta(
            name=_MODEL_NAME,
            version=_MODEL_VERSION,
            description="OwlV2 model for zero-shot object detection.",
            tags={
                "domain": "vision",
                "backend": "onnxruntime",
                "framework": "onnx",
            },
        )

    def load(
        self,
        artifact_path: str = "",
        compute_type: str = "int8",
        device: str = "auto",
    ) -> None:
        """Load the requested ONNX graph and processor from a local directory.

        Raises:
            ModelLoadError: The local graph, processor, or execution provider
                cannot be initialized.
        """
        try:
            from transformers import Owlv2Processor
        except ImportError as exc:
            raise ModelLoadError(
                _MODEL_NAME,
                "transformers is required for OwlV2 preprocessing.",
            ) from exc

        try:
            root = Path(artifact_path)
            suffix = self._compute_suffix(compute_type)
            model_path = root / "onnx" / f"model{suffix}.onnx"
            if not model_path.is_file():
                raise FileNotFoundError(
                    "OwlV2 ONNX artifact is missing. Call download() with "
                    f"compute_type='{compute_type}' before load()."
                )
            processor = _load_processor(Owlv2Processor, root)
            session = create_session(model_path, device=device)
            self._runtime = _Runtime(processor, session)

            logger.info(
                "model_loaded",
                model_name=_MODEL_NAME,
                compute_type=compute_type,
                providers=session.get_providers(),
            )
        except Exception as exc:
            self.cleanup()
            raise ModelLoadError(_MODEL_NAME, str(exc)) from exc

    def download(self, target_path: str, compute_type: str = "int8") -> None:
        """Download only one optimized OwlV2 ONNX graph and its processor."""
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
                    "merges.txt",
                    "vocab.json",
                    f"onnx/model{suffix}.onnx",
                ],
            )
        except Exception as exc:
            raise ModelLoadError(_MODEL_NAME, str(exc)) from exc

    def cleanup(self) -> None:
        """Release the active detector and its owned ONNX session reference."""
        self._runtime = None

    def predict(self, request: PredictionRequest) -> PredictionResult:
        """Detect dot-separated labels and return thresholded pixel boxes.

        Raises:
            ModelLoadError: The detector is unloaded.
            SchemaValidationError: The image, labels, or threshold are invalid.
            RuntimeError: The processor or ONNX model returned invalid results.
        """
        runtime = self._ensure_loaded()
        labels, threshold = self._extract_query(request)
        pil_image = self._prepare_image(request)

        try:
            feeds = self._prepare_feeds(runtime, labels, pil_image)
            output_meta = runtime.session.get_outputs()
            output_values = run_tensors(runtime.session, feeds)
            outputs = {
                meta.name: value
                for meta, value in zip(output_meta, output_values, strict=True)
            }

            return self._build_prediction(
                outputs, labels, threshold, pil_image.width, pil_image.height
            )
        except Exception as exc:
            raise RuntimeError(f"OwlV2 inference failed: {exc}") from exc
        finally:
            pil_image.close()

    @staticmethod
    def _extract_query(request: PredictionRequest) -> tuple[list[str], float]:
        """Parse labels and a finite probability before opening the image."""
        prompt = request.features.get("text")
        if not isinstance(prompt, str):
            raise SchemaValidationError(
                _MODEL_NAME, ["A 'text' prompt is required."]
            )
        labels = [
            label for part in prompt.split(".") if (label := part.strip())
        ]
        if not labels:
            raise SchemaValidationError(
                _MODEL_NAME, ["The 'text' prompt must contain a label."]
            )

        threshold = request.features.get("threshold", 0.1)
        if (
            isinstance(threshold, bool)
            or not isinstance(threshold, (int, float))
            or not 0 <= threshold <= 1
        ):
            raise SchemaValidationError(
                _MODEL_NAME,
                ["The 'threshold' must be a probability from 0 to 1."],
            )
        return labels, float(threshold)

    @staticmethod
    def _prepare_feeds(
        runtime: _Runtime, labels: list[str], image: PillowImage
    ) -> dict[str, NDArray[np.generic]]:
        """Prepare only the input tensors declared by the ONNX graph."""
        inputs = runtime.processor(
            text=[labels], images=image, return_tensors="np"
        )
        if not _is_mapping(inputs):
            raise TypeError("The OwlV2 processor must return a tensor mapping.")

        feeds: dict[str, NDArray[np.generic]] = {}
        for metadata in runtime.session.get_inputs():
            if metadata.name not in inputs:
                continue
            value = inputs[metadata.name]
            if not isinstance(value, np.ndarray):
                raise TypeError("A declared OwlV2 input is not a NumPy tensor.")
            feeds[metadata.name] = np.ascontiguousarray(
                cast(NDArray[np.generic], value)
            )
        return feeds

    @classmethod
    def _build_prediction(
        cls,
        outputs: Mapping[str, NDArray[np.generic]],
        labels: list[str],
        threshold: float,
        width: int,
        height: int,
    ) -> PredictionResult:
        """Validate one ONNX output batch and group detections in graph order."""
        logits, center_boxes = cls._read_outputs(outputs, len(labels))
        class_indices = np.asarray(np.argmax(logits, axis=-1), dtype=np.intp)
        max_logits = np.max(logits, axis=-1)
        # A very negative logit yields probability zero when exp overflows.
        with np.errstate(over="ignore"):
            scores = 1.0 / (1.0 + np.exp(-max_logits))
        if not np.all(np.isfinite(scores)):
            raise ValueError("OwlV2 logits returned invalid detection scores.")

        keep = scores >= threshold
        accepted_boxes = center_boxes[keep]
        if not np.all(np.isfinite(accepted_boxes)):
            raise ValueError("OwlV2 returned non-finite center boxes.")
        boxes = cast(
            _BoxMatrix, cls._scale_boxes(accepted_boxes, width, height)
        )
        selected_scores = cast(_ScoreVector, scores[keep])
        selected_classes = cast(_ClassVector, class_indices[keep])

        concepts: dict[str, _Concept] = {}
        for box, score, label_index in zip(
            boxes, selected_scores, selected_classes, strict=True
        ):
            label = labels[int(label_index)]
            concept = concepts.setdefault(label, {"count": 0, "instances": []})
            concept["count"] += 1
            concept["instances"].append(
                {
                    "score": float(score),
                    "box": [
                        float(coordinate)
                        for coordinate in cast(_BoxVector, box)
                    ],
                    "mask": None,
                }
            )

        return PredictionResult(
            model_name=_MODEL_NAME,
            model_version=_MODEL_VERSION,
            prediction={"total_objects": len(boxes), "concepts": concepts},
            confidence=1.0,
        )

    @staticmethod
    def _read_outputs(
        outputs: Mapping[str, NDArray[np.generic]], label_count: int
    ) -> tuple[NDArray[_OnnxFloat], NDArray[_OnnxFloat]]:
        """Check detector and label axes before indexing native outputs."""
        logits = outputs.get("logits")
        boxes = outputs.get("pred_boxes")
        if (
            logits is None
            or boxes is None
            or logits.ndim != 3
            or boxes.ndim != 3
            or logits.shape[0] != 1
            or boxes.shape[0] != 1
            or logits.shape[1] != boxes.shape[1]
            or logits.shape[2] != label_count
            or boxes.shape[2] != 4
        ):
            raise ValueError(
                "OwlV2 must return matching logits and center boxes."
            )
        onnx_float_types = (np.float16, np.float32, np.float64)
        if (
            logits.dtype.type not in onnx_float_types
            or boxes.dtype.type not in onnx_float_types
        ):
            raise TypeError(
                "OwlV2 logits and center boxes must be floating tensors."
            )
        return cast(NDArray[_OnnxFloat], logits[0]), cast(
            NDArray[_OnnxFloat], boxes[0]
        )

    def input_schema(self) -> ModelSchema:
        """Describe the accepted image, prompt, and probability features."""
        return {
            "type": "object",
            "required": ["image", "text"],
            "properties": {
                "image": {"type": "ndarray"},
                "text": {"type": "string"},
                "threshold": {
                    "type": "number",
                    "minimum": 0,
                    "maximum": 1,
                    "default": 0.1,
                },
            },
        }

    def output_schema(self) -> ModelSchema:
        """Describe the detection count and grouped pixel box payload."""
        return {
            "type": "object",
            "properties": {
                "total_objects": {"type": "integer"},
                "concepts": {
                    "type": "object",
                    "additionalProperties": {
                        "type": "object",
                        "properties": {
                            "count": {"type": "integer"},
                            "instances": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "score": {"type": "number"},
                                        "box": {
                                            "type": "array",
                                            "items": {"type": "number"},
                                        },
                                        "mask": {"type": ["array", "null"]},
                                    },
                                },
                            },
                        },
                    },
                },
            },
        }

    def _ensure_loaded(self) -> _Runtime:
        runtime = self._runtime
        if runtime is None:
            raise ModelLoadError(_MODEL_NAME, "Models are not loaded.")
        return runtime

    @staticmethod
    def _compute_suffix(compute_type: str) -> str:
        """Map a precision name to the ONNX Community file suffix."""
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
            return suffixes[compute_type.lower()]
        except KeyError as exc:
            raise ValueError(
                f"Unsupported OwlV2 compute type '{compute_type}'."
            ) from exc

    @staticmethod
    def _scale_boxes(
        boxes: NDArray[np.generic], width: int, height: int
    ) -> NDArray[np.float32]:
        """Convert normalized center boxes into clamped pixel corner boxes."""
        if boxes.size == 0:
            return np.empty((0, 4), dtype=np.float32)
        centers = np.asarray(boxes, dtype=np.float32)
        corners = np.empty_like(centers)
        half_width = centers[:, 2] * 0.5
        half_height = centers[:, 3] * 0.5
        corners[:, 0] = (centers[:, 0] - half_width) * width
        corners[:, 1] = (centers[:, 1] - half_height) * height
        corners[:, 2] = (centers[:, 0] + half_width) * width
        corners[:, 3] = (centers[:, 1] + half_height) * height
        corners[:, (0, 2)] = np.clip(corners[:, (0, 2)], 0, width)
        corners[:, (1, 3)] = np.clip(corners[:, (1, 3)], 0, height)
        return corners

    @staticmethod
    def _prepare_image(request: PredictionRequest) -> PillowImage:
        """Convert a nonempty Pillow-compatible array to an owned RGB image."""
        from PIL import Image

        value = request.features.get("image")
        if not isinstance(value, np.ndarray):
            raise SchemaValidationError(_MODEL_NAME, ["Invalid image format."])

        image = cast(_Array, value)
        if image.ndim not in (2, 3) or 0 in image.shape:
            raise SchemaValidationError(_MODEL_NAME, ["Invalid image shape."])
        try:
            source = Image.fromarray(image)
            try:
                return source.convert("RGB")
            finally:
                source.close()
        except (TypeError, ValueError):
            raise SchemaValidationError(
                _MODEL_NAME, ["Invalid image format."]
            ) from None
