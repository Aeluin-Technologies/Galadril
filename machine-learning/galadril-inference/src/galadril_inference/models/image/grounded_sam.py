"""Grounded SAM detection and segmentation through quantized ONNX graphs."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Buffer, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Final,
    Literal,
    Protocol,
    SupportsFloat,
    SupportsIndex,
    SupportsInt,
    TypedDict,
    TypeGuard,
    TypeIs,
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
    from PIL.Image import Image as PilImage

logger = get_logger(__name__)

_MODEL_NAME: Final = "grounded_sam"
_MODEL_VERSION: Final = "1.2.0"
_DETECTOR_REPO: Final = "onnx-community/grounding-dino-tiny-ONNX"
_SEGMENTER_REPO: Final = "onnx-community/sam-vit-base-ONNX"


class _ProcessorFactory(Protocol):
    def from_pretrained(
        self, path: str, /, *, local_files_only: bool
    ) -> object: ...


@runtime_checkable
class _Tokenizer(Protocol):
    def __call__(self, text: str, /, *, add_special_tokens: bool) -> object: ...


@runtime_checkable
class _DetectorProcessor(Protocol):
    @property
    def tokenizer(self) -> object: ...

    def __call__(
        self, *, images: PilImage, text: str, return_tensors: Literal["np"]
    ) -> object: ...


@runtime_checkable
class _SegmenterProcessor(Protocol):
    def __call__(
        self, *, images: PilImage, return_tensors: Literal["np"]
    ) -> object: ...


@dataclass(frozen=True, slots=True)
class _LoadedModels:
    detector: OnnxSession
    vision: OnnxSession
    prompt: OnnxSession
    detector_processor: _DetectorProcessor
    segmenter_processor: _SegmenterProcessor
    tokenizer: _Tokenizer


class _Detection(TypedDict):
    box: NDArray[np.float32]
    score: float
    label: str


class _Concept(TypedDict):
    count: int
    instances: list[dict[str, object]]


def _is_mapping(value: object) -> TypeIs[Mapping[object, object]]:
    return isinstance(value, Mapping)


def _processor_values(output: object) -> Mapping[object, object]:
    if not _is_mapping(output):
        raise TypeError("Grounded SAM expected named processor outputs.")
    return output


def _is_tensor(value: object) -> TypeIs[NDArray[np.generic]]:
    return isinstance(value, np.ndarray)


def _processor_tensor(value: object, name: str) -> NDArray[np.generic]:
    if not _is_tensor(value):
        raise TypeError(
            f"Grounded SAM processor output '{name}' must be a tensor."
        )
    return value


def _is_list(value: object) -> TypeGuard[Sequence[object]]:
    return isinstance(value, list)


def _is_token_list(value: object) -> TypeGuard[list[int]]:
    return _is_list(value) and all(isinstance(token, int) for token in value)


def _numeric_feature(
    features: Mapping[str, object], name: str, default: float
) -> float:
    value = features.get(name, default)
    if isinstance(value, (str, Buffer, SupportsFloat, SupportsIndex)):
        try:
            return float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise SchemaValidationError(
                _MODEL_NAME, [f"Feature '{name}' must be a number."]
            ) from exc
    raise SchemaValidationError(
        _MODEL_NAME, [f"Feature '{name}' must be a number."]
    )


def _configured_tile_size(features: Mapping[str, object]) -> int:
    name = "tile_size"
    value = features.get(name, 512)
    if isinstance(value, (str, Buffer, SupportsInt, SupportsIndex)):
        try:
            return int(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise SchemaValidationError(
                _MODEL_NAME, [f"Feature '{name}' must be an integer."]
            ) from exc
    raise SchemaValidationError(
        _MODEL_NAME, [f"Feature '{name}' must be an integer."]
    )


class GroundedSamModel(BaseModel):
    """Zero-shot object detection with optional SAM mask generation."""

    def __init__(self) -> None:
        self._loaded: _LoadedModels | None = None

    def meta(self) -> ModelMeta:
        """Return the immutable identity of this model."""
        return ModelMeta(
            name=_MODEL_NAME,
            version=_MODEL_VERSION,
            description="Quantized Grounding DINO and SAM for promptable segmentation.",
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
        """Load optimized detector, vision encoder, and prompt decoder graphs."""
        try:
            from transformers import AutoProcessor
        except ImportError as exc:
            raise ModelLoadError(
                _MODEL_NAME,
                "transformers is required for Grounded SAM preprocessing.",
            ) from exc

        try:
            loaded = self._load_models(
                AutoProcessor,
                Path(artifact_path),
                self._compute_suffix(compute_type),
                device,
            )

            logger.info(
                "model_loaded",
                model_name=_MODEL_NAME,
                compute_type=compute_type,
                detector_providers=loaded.detector.get_providers(),
                segmenter_providers=loaded.vision.get_providers(),
            )
        except Exception as exc:
            self.cleanup()
            raise ModelLoadError(_MODEL_NAME, str(exc)) from exc

        self._loaded = loaded

    @staticmethod
    def _load_models(
        factory: _ProcessorFactory,
        root: Path,
        suffix: str,
        device: str,
    ) -> _LoadedModels:
        """Resolve one complete local processor and ONNX model set."""
        detector_root = root / "grounding-dino"
        segmenter_root = root / "sam-vit-base"
        detector_path = detector_root / "onnx" / f"model{suffix}.onnx"
        vision_path = segmenter_root / "onnx" / f"vision_encoder{suffix}.onnx"
        prompt_path = (
            segmenter_root
            / "onnx"
            / f"prompt_encoder_mask_decoder{suffix}.onnx"
        )
        missing = [
            str(path)
            for path in (detector_path, vision_path, prompt_path)
            if not path.is_file()
        ]
        if missing:
            raise FileNotFoundError(
                "Grounded SAM ONNX artifacts are missing: " + ", ".join(missing)
            )

        detector_processor = factory.from_pretrained(
            str(detector_root), local_files_only=True
        )
        segmenter_processor = factory.from_pretrained(
            str(segmenter_root), local_files_only=True
        )
        if not isinstance(detector_processor, _DetectorProcessor):
            raise TypeError("Grounded SAM requires a detector processor.")
        if not isinstance(segmenter_processor, _SegmenterProcessor):
            raise TypeError("Grounded SAM requires a segmenter processor.")
        tokenizer = detector_processor.tokenizer
        if not isinstance(tokenizer, _Tokenizer):
            raise TypeError("Grounded SAM requires a detector tokenizer.")

        return _LoadedModels(
            detector=create_session(detector_path, device=device),
            vision=create_session(vision_path, device=device),
            prompt=create_session(prompt_path, device=device),
            detector_processor=detector_processor,
            segmenter_processor=segmenter_processor,
            tokenizer=tokenizer,
        )

    def download(self, target_path: str, compute_type: str = "int8") -> None:
        """Download only the selected ONNX precision and processor assets."""
        try:
            from huggingface_hub import snapshot_download
        except ImportError as exc:
            raise ModelLoadError(
                _MODEL_NAME, "huggingface_hub is not installed."
            ) from exc

        root = Path(target_path)
        detector_dir = root / "grounding-dino"
        segmenter_dir = root / "sam-vit-base"
        suffix = self._compute_suffix(compute_type)

        try:
            detector_dir.mkdir(parents=True, exist_ok=True)
            segmenter_dir.mkdir(parents=True, exist_ok=True)
            snapshot_download(
                repo_id=_DETECTOR_REPO,
                local_dir=str(detector_dir),
                allow_patterns=[
                    "*.json",
                    "vocab.txt",
                    f"onnx/model{suffix}.onnx",
                ],
            )
            snapshot_download(
                repo_id=_SEGMENTER_REPO,
                local_dir=str(segmenter_dir),
                allow_patterns=[
                    "*.json",
                    f"onnx/vision_encoder{suffix}.onnx",
                    f"onnx/prompt_encoder_mask_decoder{suffix}.onnx",
                ],
            )
        except Exception as exc:
            raise ModelLoadError(_MODEL_NAME, str(exc)) from exc

    def cleanup(self) -> None:
        """Release native sessions and processor state."""
        self._loaded = None

    def predict(self, request: PredictionRequest) -> PredictionResult:
        """Detect prompted concepts and optionally generate instance masks."""
        loaded = self._ensure_loaded()
        from PIL import Image

        image = self._extract_image(request)
        pil_image = Image.fromarray(image).convert("RGB")
        labels = self._extract_labels(request.features.get("text"))
        threshold = _numeric_feature(request.features, "threshold", 0.2)
        return_masks = bool(request.features.get("return_masks", False))
        use_tiling = bool(request.features.get("use_tiling", False))
        tile_size = _configured_tile_size(request.features)
        tile_overlap = _numeric_feature(request.features, "tile_overlap", 0.25)
        nms_threshold = _numeric_feature(request.features, "nms_threshold", 0.4)

        if not 0.0 <= threshold <= 1.0:
            raise SchemaValidationError(
                _MODEL_NAME, ["Feature 'threshold' must be between 0 and 1."]
            )
        if not 0.0 <= tile_overlap < 1.0:
            raise SchemaValidationError(
                _MODEL_NAME, ["Feature 'tile_overlap' must be in [0, 1)."]
            )
        if tile_size < 1:
            raise SchemaValidationError(
                _MODEL_NAME, ["Feature 'tile_size' must be positive."]
            )

        try:
            detections = self._detect(
                loaded,
                pil_image,
                labels,
                threshold=threshold,
                use_tiling=use_tiling,
                tile_size=tile_size,
                tile_overlap=tile_overlap,
            )
            detections = self._nms_by_label(detections, nms_threshold)
            if not detections:
                return self._result({"total_objects": 0, "concepts": {}})

            masks: list[NDArray[np.uint8]] | None = None
            if return_masks:
                boxes = np.asarray(
                    [detection["box"] for detection in detections],
                    dtype=np.float32,
                )
                masks = self._segment(loaded, pil_image, boxes)

            concepts: dict[str, _Concept] = {}
            for index, detection in enumerate(detections):
                concept = concepts.setdefault(
                    detection["label"], {"count": 0, "instances": []}
                )
                concept["count"] += 1
                mask: object = (
                    masks[index].tolist() if masks is not None else None
                )
                concept["instances"].append(
                    {
                        "score": detection["score"],
                        "box": [
                            float(value) for value in detection["box"].flat
                        ],
                        "mask": mask,
                    }
                )

            return self._result(
                {"total_objects": len(detections), "concepts": concepts}
            )
        except SchemaValidationError:
            raise
        except Exception as exc:
            raise RuntimeError(f"Grounded SAM inference failed: {exc}") from exc

    def _detect(
        self,
        loaded: _LoadedModels,
        image: PilImage,
        labels: list[str],
        *,
        threshold: float,
        use_tiling: bool,
        tile_size: int,
        tile_overlap: float,
    ) -> list[_Detection]:
        """Run detection over one image or overlapping tiles."""
        if not use_tiling:
            return self._detect_tile(loaded, image, labels, threshold, 0, 0)

        width, height = image.size
        stride = max(1, int(tile_size * (1.0 - tile_overlap)))
        detections: list[_Detection] = []
        for y in range(0, height, stride):
            for x in range(0, width, stride):
                right = min(x + tile_size, width)
                bottom = min(y + tile_size, height)
                tile = image.crop((x, y, right, bottom))
                detections.extend(
                    self._detect_tile(loaded, tile, labels, threshold, x, y)
                )
        return detections

    def _detect_tile(
        self,
        loaded: _LoadedModels,
        image: PilImage,
        labels: list[str],
        threshold: float,
        offset_x: int,
        offset_y: int,
    ) -> list[_Detection]:
        """Run Grounding DINO and map token logits back to prompt labels."""
        prompt = ". ".join(label.rstrip(".") for label in labels) + "."
        values = _processor_values(
            loaded.detector_processor(
                images=image, text=prompt, return_tensors="np"
            )
        )
        feeds = self._session_feeds(loaded.detector, values)
        output_meta = loaded.detector.get_outputs()
        output_values = run_tensors(loaded.detector, feeds)
        outputs = {
            meta.name: value
            for meta, value in zip(output_meta, output_values, strict=True)
        }
        logits = np.asarray(outputs["logits"], dtype=np.float32)[0, ...]
        boxes = np.asarray(outputs["pred_boxes"], dtype=np.float32)[0, ...]
        input_ids = np.asarray(
            _processor_tensor(values["input_ids"], "input_ids"), dtype=np.int64
        )[0, ...]
        token_spans = self._label_token_spans(
            loaded.tokenizer, input_ids, labels
        )

        label_scores = np.empty(
            (np.size(logits, axis=0), len(labels)), dtype=np.float32
        )
        for index, positions in enumerate(token_spans):
            label_scores[:, index] = np.max(logits[:, positions], axis=1)
        label_scores = 1.0 / (1.0 + np.exp(-label_scores))
        label_indices = np.argmax(label_scores, axis=1)
        scores = label_scores[
            np.arange(np.size(label_scores, axis=0)), label_indices
        ]
        keep = scores >= threshold
        pixel_boxes = self._scale_boxes(boxes[keep], image.width, image.height)
        pixel_boxes[:, (0, 2)] += offset_x
        pixel_boxes[:, (1, 3)] += offset_y

        return [
            {
                "box": pixel_boxes[index, ...],
                "score": float(score),
                "label": labels[int(label_index)].rstrip("."),
            }
            for index, (score, label_index) in enumerate(
                zip(scores[keep].flat, label_indices[keep].flat, strict=True)
            )
        ]

    @classmethod
    def _label_token_spans(
        cls,
        tokenizer: _Tokenizer,
        input_ids: NDArray[np.int64],
        labels: list[str],
    ) -> list[NDArray[np.int64]]:
        """Find each candidate label's token positions inside the combined prompt."""
        if input_ids.ndim != 1:
            raise TypeError(
                "Grounded SAM requires a vector of prompt token IDs."
            )
        spans: list[NDArray[np.int64]] = []
        cursor = 0
        ids = [int(token) for token in input_ids.flat]
        for label in labels:
            encoded = _processor_values(
                tokenizer(label.rstrip("."), add_special_tokens=False)
            )["input_ids"]
            if not _is_token_list(encoded):
                raise TypeError(
                    "Grounded SAM tokenizer must return integer token IDs."
                )
            positions = cls._find_subsequence(ids, encoded, cursor)
            if positions is None:
                raise RuntimeError(
                    f"Unable to align detector tokens for '{label}'."
                )
            start, stop = positions
            spans.append(np.arange(start, stop, dtype=np.int64))
            cursor = stop
        return spans

    def _segment(
        self,
        loaded: _LoadedModels,
        image: PilImage,
        boxes: NDArray[np.float32],
    ) -> list[NDArray[np.uint8]]:
        """Encode an image once and decode a mask for every detected box."""
        vision = loaded.vision
        prompt = loaded.prompt
        values = _processor_values(
            loaded.segmenter_processor(images=image, return_tensors="np")
        )
        vision_feeds = self._session_feeds(vision, values)
        vision_meta = vision.get_outputs()
        vision_values = run_tensors(vision, vision_feeds)
        vision_outputs = {
            meta.name: value
            for meta, value in zip(vision_meta, vision_values, strict=True)
        }

        original_size = np.asarray(
            _processor_tensor(values["original_sizes"], "original_sizes"),
            dtype=np.int64,
        )[0, ...]
        reshaped_size = np.asarray(
            _processor_tensor(
                values["reshaped_input_sizes"], "reshaped_input_sizes"
            ),
            dtype=np.int64,
        )[0, ...]
        scale = np.asarray(
            [
                reshaped_size.flat[1] / original_size.flat[1],
                reshaped_size.flat[0] / original_size.flat[0],
            ],
            dtype=np.float32,
        )
        box_count = np.size(boxes, axis=0)
        points = boxes.reshape(1, box_count, 2, 2).copy()
        points[..., 0] *= scale.flat[0]
        points[..., 1] *= scale.flat[1]
        labels = np.broadcast_to(
            np.asarray([2, 3], dtype=np.int64),
            (1, box_count, 2),
        )
        prompt_feeds = {
            "input_points": np.ascontiguousarray(points),
            "input_labels": np.ascontiguousarray(labels),
            "image_embeddings": vision_outputs["image_embeddings"],
            "image_positional_embeddings": vision_outputs[
                "image_positional_embeddings"
            ],
        }
        prompt_meta = prompt.get_outputs()
        prompt_values = run_tensors(prompt, prompt_feeds)
        prompt_outputs = {
            meta.name: value
            for meta, value in zip(prompt_meta, prompt_values, strict=True)
        }
        iou_scores = prompt_outputs["iou_scores"][0, ...]
        candidates = prompt_outputs["pred_masks"][0, ...]
        best = np.argmax(iou_scores, axis=-1)
        selected = candidates[np.arange(np.size(candidates, axis=0)), best]
        return self._resize_masks(selected, reshaped_size, original_size)

    @staticmethod
    def _resize_masks(
        masks: NDArray[np.generic],
        reshaped_size: NDArray[np.int64],
        original_size: NDArray[np.int64],
    ) -> list[NDArray[np.uint8]]:
        """Remove SAM padding and resize low-resolution logits to input geometry."""
        from PIL import Image

        mask_height = np.size(masks, axis=-2)
        mask_width = np.size(masks, axis=-1)
        crop_height = max(
            1, round(float(reshaped_size.flat[0]) / 1024 * mask_height)
        )
        crop_width = max(
            1, round(float(reshaped_size.flat[1]) / 1024 * mask_width)
        )
        output_size = (int(original_size.flat[1]), int(original_size.flat[0]))
        resized: list[NDArray[np.uint8]] = []
        for index in range(np.size(masks, axis=0)):
            cropped = np.ascontiguousarray(
                masks[index, :crop_height, :crop_width]
            )
            image = Image.fromarray(cropped.astype(np.float32), mode="F")
            image = image.resize(
                output_size, resample=Image.Resampling.BILINEAR
            )
            resized.append((np.asarray(image) > 0.0).astype(np.uint8))
        return resized

    @classmethod
    def _nms_by_label(
        cls, detections: list[_Detection], threshold: float
    ) -> list[_Detection]:
        """Apply allocation-conscious NumPy NMS independently per concept."""
        grouped: dict[str, list[_Detection]] = defaultdict(list)
        for detection in detections:
            grouped[detection["label"]].append(detection)

        kept: list[_Detection] = []
        for group in grouped.values():
            boxes = np.asarray(
                [item["box"] for item in group], dtype=np.float32
            )
            scores = np.asarray(
                [item["score"] for item in group], dtype=np.float32
            )
            kept.extend(
                group[index] for index in cls._nms(boxes, scores, threshold)
            )
        return kept

    @staticmethod
    def _nms(
        boxes: NDArray[np.float32],
        scores: NDArray[np.float32],
        threshold: float,
    ) -> list[int]:
        """Return indices retained by greedy intersection-over-union suppression."""
        if boxes.size == 0:
            return []
        x1, y1, x2, y2 = boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]
        areas = np.maximum(0.0, x2 - x1) * np.maximum(0.0, y2 - y1)
        order = np.argsort(scores)[::-1]
        keep: list[int] = []
        while order.size:
            current = int(order.flat[0])
            keep.append(current)
            if order.size == 1:
                break
            remaining = order[1:]
            intersection_width = np.maximum(
                0.0,
                np.minimum(x2[current], x2[remaining])
                - np.maximum(x1[current], x1[remaining]),
            )
            intersection_height = np.maximum(
                0.0,
                np.minimum(y2[current], y2[remaining])
                - np.maximum(y1[current], y1[remaining]),
            )
            intersection = intersection_width * intersection_height
            union = np.subtract(
                np.add(areas[current : current + 1], areas[remaining]),
                intersection,
            )
            iou = np.divide(
                intersection,
                union,
                out=np.zeros_like(intersection),
                where=union > 0.0,
            )
            order = remaining[iou <= threshold]
        return keep

    @staticmethod
    def _scale_boxes(
        boxes: NDArray[np.float32], width: int, height: int
    ) -> NDArray[np.float32]:
        """Convert normalized center boxes to clamped pixel corner boxes."""
        if boxes.size == 0:
            return np.empty((0, 4), dtype=np.float32)
        corners = np.empty_like(boxes)
        half_width = boxes[:, 2] * 0.5
        half_height = boxes[:, 3] * 0.5
        corners[:, 0] = (boxes[:, 0] - half_width) * width
        corners[:, 1] = (boxes[:, 1] - half_height) * height
        corners[:, 2] = (boxes[:, 0] + half_width) * width
        corners[:, 3] = (boxes[:, 1] + half_height) * height
        corners[:, (0, 2)] = np.clip(corners[:, (0, 2)], 0, width)
        corners[:, (1, 3)] = np.clip(corners[:, (1, 3)], 0, height)
        return corners

    @staticmethod
    def _find_subsequence(
        values: list[int], expected: list[int], start: int
    ) -> tuple[int, int] | None:
        """Find a token sequence without allocating sliding windows."""
        if not expected:
            return None
        stop = len(values) - len(expected) + 1
        for index in range(start, stop):
            if values[index : index + len(expected)] == expected:
                return index, index + len(expected)
        return None

    @staticmethod
    def _session_feeds(
        session: OnnxSession, values: Mapping[object, object]
    ) -> dict[str, NDArray[np.generic]]:
        """Filter processor outputs to graph inputs and ensure contiguous buffers."""
        input_names = {value.name for value in session.get_inputs()}
        return {
            key: np.ascontiguousarray(_processor_tensor(value, key))
            for key, value in values.items()
            if isinstance(key, str) and key in input_names
        }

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
                f"Unsupported Grounded SAM compute type '{compute_type}'."
            ) from exc

    @staticmethod
    def _extract_labels(raw_text: object) -> list[str]:
        """Validate a period-delimited string or explicit prompt list."""
        if isinstance(raw_text, str):
            labels = [
                value.strip() for value in raw_text.split(".") if value.strip()
            ]
        elif _is_list(raw_text):
            labels = [
                value.strip()
                for value in raw_text
                if isinstance(value, str) and value.strip()
            ]
        else:
            labels = []
        if not labels:
            raise SchemaValidationError(_MODEL_NAME, ["Missing 'text' prompt."])
        return labels

    @staticmethod
    def _extract_image(request: PredictionRequest) -> NDArray[np.uint8]:
        """Validate and return an RGB image buffer."""
        image = request.features.get("image")
        if not _is_tensor(image):
            raise SchemaValidationError(_MODEL_NAME, ["Invalid image format."])
        if image.ndim != 3 or image.shape[2] != 3 or image.dtype != np.uint8:
            raise SchemaValidationError(
                _MODEL_NAME,
                ["Image must be a uint8 array with shape (H, W, 3)."],
            )
        return np.asarray(image, dtype=np.uint8)

    def _ensure_loaded(self) -> _LoadedModels:
        """Keep one processor and session set for the whole prediction."""
        loaded = self._loaded
        if loaded is None:
            raise ModelLoadError(_MODEL_NAME, "Models are not loaded.")
        return loaded

    @staticmethod
    def _result(prediction: Mapping[str, object]) -> PredictionResult:
        """Build a successful prediction result."""
        return PredictionResult(
            model_name=_MODEL_NAME,
            model_version=_MODEL_VERSION,
            prediction=prediction,
            confidence=1.0,
        )

    def input_schema(self) -> ModelSchema:
        """Return the JSON input schema."""
        return {
            "type": "object",
            "required": ["image", "text"],
            "properties": {
                "image": {"type": "ndarray"},
                "text": {"type": ["string", "array"]},
                "threshold": {"type": "number", "default": 0.2},
                "use_tiling": {"type": "boolean", "default": False},
                "tile_size": {"type": "integer", "default": 512},
                "tile_overlap": {"type": "number", "default": 0.25},
                "nms_threshold": {"type": "number", "default": 0.4},
                "return_masks": {"type": "boolean", "default": False},
            },
        }

    def output_schema(self) -> ModelSchema:
        """Return the JSON output schema."""
        return {
            "type": "object",
            "properties": {
                "total_objects": {"type": "integer"},
                "concepts": {"type": "object"},
            },
            "required": ["total_objects", "concepts"],
        }
