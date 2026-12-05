"""GOT-OCR 2.0 model for unified end-to-end OCR."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from enum import StrEnum, unique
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

if TYPE_CHECKING:
    from PIL.Image import Image as PillowImage
    from torch import Tensor

type _ImageArray = np.ndarray[tuple[int, ...], np.dtype[np.generic]]

logger = get_logger(__name__)

_MODEL_NAME = "got_ocr"
_MODEL_VERSION = "2.0.0"


@unique
class GotOcrAction(StrEnum):
    """Supported inference actions for the GOT-OCR model."""

    SINGLE_PAGE = "single_page"
    MULTI_PAGE = "multi_page"
    REGION = "region"


@runtime_checkable
class _PretrainedLoader(Protocol):
    def from_pretrained(self, artifact: str, **options: object) -> object: ...


@runtime_checkable
class _Processor(Protocol):
    tokenizer: object

    def __call__(
        self, images: PillowImage | list[PillowImage], **options: object
    ) -> object: ...

    def decode(
        self, tokens: Tensor, *, skip_special_tokens: bool
    ) -> object: ...


@runtime_checkable
class _Model(Protocol):
    def eval(self) -> object: ...
    def generate(self, **options: object) -> object: ...


@dataclass(frozen=True, slots=True)
class _Runtime:
    model: _Model
    processor: _Processor
    device: str


class _ProcessorOptions(TypedDict, total=False):
    return_tensors: str
    format: bool
    multi_page: bool
    box: list[int]
    color: str


def _load_native(loader: object, artifact: str, **options: object) -> object:
    if not isinstance(loader, _PretrainedLoader):
        raise TypeError("Transformers does not provide a GOT-OCR loader.")
    return loader.from_pretrained(artifact, **options)


def _is_mapping(value: object) -> TypeGuard[Mapping[object, object]]:
    return isinstance(value, Mapping)


def _is_pages(value: object) -> TypeGuard[Sequence[object]]:
    return isinstance(value, list)


def _is_coordinates(value: object) -> TypeGuard[Sequence[object]]:
    return isinstance(value, (list, tuple))


class GotOcrModel(BaseModel):
    """StepFun GOT-OCR 2.0 model for image-to-text formatting."""

    def __init__(self) -> None:
        """Initialize an unloaded GOT-OCR detector."""
        self._runtime: _Runtime | None = None

    def meta(self) -> ModelMeta:
        """Return the immutable identity of this model."""
        return ModelMeta(
            name=_MODEL_NAME,
            version=_MODEL_VERSION,
            description="Unified OCR model capable of formatted text, multi-page, and region extraction.",
            tags={
                "domain": "ocr",
                "backend": "transformers",
                "framework": "pytorch",
            },
            deprecated=True,
        )

    def load(self, artifact_path: str = "stepfun-ai/GOT-OCR-2.0-hf") -> None:
        """Load a native Transformers checkpoint and publish the ready pair.

        Raises:
            ModelLoadError: Transformers, Torch, or a required artifact is unavailable.
        """
        try:
            import torch
            from transformers import AutoModelForImageTextToText, AutoProcessor
        except ImportError as exc:
            raise ModelLoadError(
                _MODEL_NAME,
                "transformers or torch is not installed.",
            ) from exc

        try:
            device = "cuda" if torch.cuda.is_available() else "cpu"
            dtype = torch.bfloat16 if device == "cuda" else torch.float32
            model = _load_native(
                AutoModelForImageTextToText,
                artifact_path,
                dtype=dtype,
                device_map=device,
                trust_remote_code=False,
                use_safetensors=True,
            )
            processor = _load_native(
                AutoProcessor, artifact_path, trust_remote_code=False
            )
            if not isinstance(model, _Model) or not isinstance(
                processor, _Processor
            ):
                raise TypeError(
                    "Transformers returned an incompatible GOT-OCR runtime."
                )
            model.eval()
            self._runtime = _Runtime(model, processor, device)

            logger.info("model_loaded", model_name=_MODEL_NAME, device=device)
        except Exception as exc:
            raise ModelLoadError(_MODEL_NAME, str(exc)) from exc

    def download(self, target_path: str) -> None:
        """Download the GOT-OCR checkpoint into target_path."""
        try:
            from huggingface_hub import snapshot_download
        except ImportError as exc:
            raise ModelLoadError(
                _MODEL_NAME,
                "huggingface_hub is not installed.",
            ) from exc

        try:
            Path(target_path).mkdir(parents=True, exist_ok=True)
            snapshot_download(
                repo_id="stepfun-ai/GOT-OCR-2.0-hf",
                local_dir=target_path,
            )
        except Exception as exc:
            raise ModelLoadError(_MODEL_NAME, str(exc)) from exc

    def cleanup(self) -> None:
        """Release the initialized model and cached accelerator allocations."""
        self._runtime = None
        try:
            import torch
        except ImportError:
            return

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        logger.info("model_cleaned_up", model_name=_MODEL_NAME)

    def predict(self, request: PredictionRequest) -> PredictionResult:
        """Recognize one image, an ordered document, or a selected region.

        Raises:
            ModelLoadError: The model is unloaded.
            SchemaValidationError: The requested action or its inputs are invalid.
            RuntimeError: Native preprocessing or generation failed.
        """
        runtime = self._ensure_loaded()
        action = self._extract_action(request)
        options: _ProcessorOptions = {"return_tensors": "pt"}

        if action is GotOcrAction.MULTI_PAGE:
            pages = request.features.get("images")
            if not _is_pages(pages) or not pages:
                raise SchemaValidationError(
                    _MODEL_NAME,
                    ["Feature 'images' must be a non-empty image list."],
                )
            images = [self._image(page) for page in pages]
            options["multi_page"] = True
        else:
            images = [self._image(request.features.get("image"))]

        if action is GotOcrAction.REGION:
            self._configure_region(request, images[0], options)
        else:
            formatted = request.features.get("format", True)
            if not isinstance(formatted, bool):
                raise SchemaValidationError(
                    _MODEL_NAME, ["Feature 'format' must be a boolean."]
                )
            options["format"] = formatted

        return self._generate_text(runtime, images, options)

    @staticmethod
    def _configure_region(
        request: PredictionRequest,
        image: _ImageArray,
        options: _ProcessorOptions,
    ) -> None:
        """Give the processor owned coordinates for its in-place normalization."""
        color = request.features.get("color")
        if color is not None:
            if not isinstance(color, str):
                raise SchemaValidationError(
                    _MODEL_NAME, ["Feature 'color' must be text."]
                )
            if color.strip():
                options["color"] = color

        raw_box = request.features.get("box")
        if raw_box is not None:
            if not _is_coordinates(raw_box) or len(raw_box) != 4:
                raise SchemaValidationError(
                    _MODEL_NAME,
                    ["Feature 'box' must contain four coordinates."],
                )

            box: list[int] = []
            for coordinate in raw_box:
                if isinstance(coordinate, bool) or not isinstance(
                    coordinate, int
                ):
                    raise SchemaValidationError(
                        _MODEL_NAME, ["Feature 'box' must contain integers."]
                    )
                box.append(coordinate)

            height, width = image.shape[:2]
            x1, y1, x2, y2 = box
            if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
                raise SchemaValidationError(
                    _MODEL_NAME,
                    ["Feature 'box' is outside the image or has no area."],
                )
            options["box"] = box

        if "color" not in options and "box" not in options:
            raise SchemaValidationError(
                _MODEL_NAME, ["Region OCR requires 'color' or 'box'."]
            )

    def _generate_text(
        self,
        runtime: _Runtime,
        images: list[_ImageArray],
        options: _ProcessorOptions,
    ) -> PredictionResult:
        """Preprocess one document, own its images, and decode only new tokens."""
        import torch

        with ExitStack() as stack:
            prepared_images: list[PillowImage] = []
            for image in images:
                prepared_image = self._to_pil_rgb(image)
                stack.callback(prepared_image.close)
                prepared_images.append(prepared_image)

            try:
                prepared = runtime.processor(
                    prepared_images
                    if options.get("multi_page")
                    else prepared_images[0],
                    **options,
                )
                inputs = self._tensor_inputs(prepared, runtime.device)
                token_ids = inputs.get("input_ids")
                if (
                    token_ids is None
                    or token_ids.ndim != 2
                    or token_ids.shape[0] != 1
                ):
                    raise TypeError(
                        "GOT-OCR preprocessing must produce one token sequence."
                    )

                with torch.no_grad():
                    generated = runtime.model.generate(
                        **inputs,
                        do_sample=False,
                        tokenizer=runtime.processor.tokenizer,
                        stop_strings="<|im_end|>",
                        max_new_tokens=4096,
                    )

                if (
                    not isinstance(generated, torch.Tensor)
                    or generated.ndim != 2
                    or generated.shape[0] != 1
                    or generated.shape[1] < token_ids.shape[1]
                ):
                    raise TypeError(
                        "GOT-OCR generation returned an invalid token sequence."
                    )
                text = runtime.processor.decode(
                    generated[0, token_ids.shape[1] :], skip_special_tokens=True
                )
                if not isinstance(text, str):
                    raise TypeError("GOT-OCR decoding must return text.")

                return PredictionResult(
                    model_name=_MODEL_NAME,
                    model_version=_MODEL_VERSION,
                    prediction={"text": text},
                    confidence=1.0,
                )
            except Exception as exc:
                raise RuntimeError(f"GOT-OCR inference failed: {exc}") from exc

    @staticmethod
    def _tensor_inputs(value: object, device: str) -> dict[str, Tensor]:
        """Accept only named Torch tensors from the native processor."""
        import torch

        if not _is_mapping(value):
            raise TypeError(
                "GOT-OCR preprocessing must return a tensor mapping."
            )

        inputs: dict[str, Tensor] = {}
        for key, tensor in value.items():
            if not isinstance(key, str) or not isinstance(tensor, torch.Tensor):
                raise TypeError(
                    "GOT-OCR preprocessing returned an invalid tensor input."
                )
            inputs[key] = tensor.to(device)
        return inputs

    def input_schema(self) -> ModelSchema:
        """Return the JSON schema for inputs."""
        return {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [a.value for a in GotOcrAction],
                },
                "image": {"type": "ndarray"},
                "images": {"type": "array"},
                "format": {"type": "boolean", "default": True},
                "box": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "minItems": 4,
                    "maxItems": 4,
                },
                "color": {"type": "string"},
            },
        }

    def output_schema(self) -> ModelSchema:
        """Return the JSON schema for outputs."""
        return {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
            },
        }

    def _ensure_loaded(self) -> _Runtime:
        """Return one consistent model and processor pair."""
        runtime = self._runtime
        if runtime is None:
            raise ModelLoadError(_MODEL_NAME, "Model is not loaded.")
        return runtime

    @staticmethod
    def _extract_action(request: PredictionRequest) -> GotOcrAction:
        """Extract or infer the requested action based on provided features."""
        raw_action = request.features.get("action")
        if raw_action is not None:
            try:
                return GotOcrAction(raw_action)
            except ValueError as exc:
                raise SchemaValidationError(
                    _MODEL_NAME, [f"Invalid action '{raw_action}'."]
                ) from exc

        features = request.features
        if "images" in features and isinstance(features["images"], list):
            return GotOcrAction.MULTI_PAGE
        if "box" in features or "color" in features:
            return GotOcrAction.REGION
        if "image" in features:
            return GotOcrAction.SINGLE_PAGE

        raise SchemaValidationError(
            _MODEL_NAME,
            [
                "Cannot infer action. Missing required features: 'image', 'images', 'box', or 'color'."
            ],
        )

    @staticmethod
    def _image(value: object) -> _ImageArray:
        """Accept a nonempty raster array before allocating a Pillow image."""
        if not isinstance(value, np.ndarray):
            raise SchemaValidationError(
                _MODEL_NAME, ["Image must be a numpy array."]
            )

        image = cast(_ImageArray, value)
        if image.ndim not in (2, 3) or 0 in image.shape:
            raise SchemaValidationError(_MODEL_NAME, ["Invalid image shape."])
        return image

    @staticmethod
    def _to_pil_rgb(image: _ImageArray) -> PillowImage:
        """Convert a raster to RGB, closing its intermediate image on every path."""
        from PIL import Image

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
