"""GeoCLIP image geolocation and GPS embeddings over bounded inputs."""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Annotated,
    BinaryIO,
    Final,
    Literal,
    Protocol,
    TypedDict,
    TypeGuard,
    TypeIs,
    runtime_checkable,
)

from PIL import Image
from pydantic import Field, TypeAdapter, ValidationError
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
    from torch import Tensor

logger = get_logger(__name__)

_MODEL_NAME: Final = "geoclip"
_MODEL_VERSION: Final = "1.0.0"
_MAX_IMAGE_BYTES: Final = 32 * 1024**2
_MAX_IMAGE_PIXELS: Final = 64 * 1024**2
_MAX_GALLERY_POINTS: Final = 100_000
_MAX_GPS_BATCH: Final = 1024
_MAX_EMBEDDING_WIDTH: Final = 512

type _Device = Literal["cpu", "cuda", "mps"]
type _Latitude = Annotated[float, Field(strict=True, ge=-90, le=90)]
type _Longitude = Annotated[float, Field(strict=True, ge=-180, le=180)]
type _Point = tuple[_Latitude, _Longitude]
_POINT: Final[TypeAdapter[_Point]] = TypeAdapter(_Point)


class _NativeModule(Protocol):
    def to(self, device: str, /) -> object: ...

    def eval(self) -> object: ...


@runtime_checkable
class _ImageLocator(_NativeModule, Protocol):
    @property
    def gps_gallery(self) -> object: ...

    def predict(self, source: BinaryIO, /, *, top_k: int) -> object: ...


@runtime_checkable
class _LocationEncoder(_NativeModule, Protocol):
    def __call__(self, value: Tensor, /) -> object: ...


@runtime_checkable
class _GeoCLIP(Protocol):
    def GeoCLIP(self) -> object: ...

    def LocationEncoder(self) -> object: ...


class _TensorRows(Protocol):
    def tolist(self) -> list[list[float]]: ...


class _TensorVector(Protocol):
    def tolist(self) -> list[float]: ...


@dataclass(frozen=True, slots=True)
class _LoadedGeoCLIP:
    image_locator: _ImageLocator
    location_encoder: _LocationEncoder
    device: _Device
    gallery_points: int


class _LocationPrediction(TypedDict):
    latitude: float
    longitude: float
    probability: float


def _is_list(value: object) -> TypeGuard[Sequence[object]]:
    return isinstance(value, list)


def _is_tuple(value: object) -> TypeIs[tuple[object, ...]]:
    return isinstance(value, tuple)


def _float_rows(values: _TensorRows) -> list[list[float]]:
    return values.tolist()


def _float_vector(values: _TensorVector) -> list[float]:
    return values.tolist()


def _parse_points(value: object) -> list[_Point]:
    if not _is_list(value) or not 1 <= len(value) <= _MAX_GPS_BATCH:
        raise SchemaValidationError(
            _MODEL_NAME,
            [
                f"'gps_data' must contain one pair or up to {_MAX_GPS_BATCH} coordinate pairs."
            ],
        )

    rows = value if _is_list(value[0]) else (value,)
    try:
        return [_POINT.validate_python(row) for row in rows]
    except ValidationError:
        raise SchemaValidationError(
            _MODEL_NAME,
            [
                "'gps_data' requires numeric [latitude, longitude] pairs in geographic bounds."
            ],
        ) from None


def _read_only_image(path: str, flags: int) -> int:
    return os.open(path, flags | os.O_NONBLOCK)


def _validate_image(source: BinaryIO) -> None:
    metadata = os.fstat(source.fileno())
    if (
        not stat.S_ISREG(metadata.st_mode)
        or not 0 < metadata.st_size <= _MAX_IMAGE_BYTES
    ):
        raise SchemaValidationError(
            _MODEL_NAME,
            ["The image must be a non-empty local file within the byte limit."],
        )

    with Image.open(source) as image:
        if image.width * image.height > _MAX_IMAGE_PIXELS:
            raise SchemaValidationError(
                _MODEL_NAME, ["The image exceeds the pixel limit."]
            )
    source.seek(0)


def _image_predictions(
    raw_predictions: object, top_k: int
) -> list[_LocationPrediction]:
    from torch import Tensor, isfinite

    if not _is_tuple(raw_predictions) or len(raw_predictions) != 2:
        raise ValueError("GeoCLIP image model returned an invalid result.")
    locations, probabilities = raw_predictions
    if (
        not isinstance(locations, Tensor)
        or not isinstance(probabilities, Tensor)
        or locations.shape != (top_k, 2)
        or probabilities.shape != (top_k,)
        or not locations.is_floating_point()
        or not probabilities.is_floating_point()
    ):
        raise ValueError("GeoCLIP image tensor shapes or dtypes do not match.")

    coordinates = locations.detach().cpu()
    scores = probabilities.detach().cpu()
    latitude, longitude = coordinates.unbind(dim=1)
    if (
        not isfinite(coordinates).all()
        or not ((latitude >= -90) & (latitude <= 90)).all()
        or not ((longitude >= -180) & (longitude <= 180)).all()
        or not isfinite(scores).all()
        or not ((scores >= 0) & (scores <= 1)).all()
    ):
        raise ValueError("GeoCLIP image predictions are outside valid ranges.")

    return [
        {"latitude": lat, "longitude": lon, "probability": score}
        for (lat, lon), score in zip(
            _float_rows(coordinates), _float_vector(scores), strict=True
        )
    ]


def _predict_image(
    loaded: _LoadedGeoCLIP, features: Mapping[str, object]
) -> PredictionResult:
    path = features.get("image_path")
    if not isinstance(path, (str, Path)) or not path or "\0" in str(path):
        raise SchemaValidationError(
            _MODEL_NAME, ["'image_path' must identify a local image file."]
        )
    top_k = features.get("top_k", 5)
    if (
        isinstance(top_k, bool)
        or not isinstance(top_k, int)
        or not 1 <= top_k <= loaded.gallery_points
    ):
        raise SchemaValidationError(
            _MODEL_NAME,
            [f"'top_k' must be an integer from 1 to {loaded.gallery_points}."],
        )

    try:
        with open(path, "rb", opener=_read_only_image) as source:
            _validate_image(source)
            raw_predictions = loaded.image_locator.predict(source, top_k=top_k)
            predictions = _image_predictions(raw_predictions, top_k)
    except FileNotFoundError:
        raise FileNotFoundError("GeoCLIP image file was not found.") from None
    except SchemaValidationError:
        raise
    except (OSError, Image.DecompressionBombError):
        raise SchemaValidationError(
            _MODEL_NAME, ["Unable to read the local image."]
        ) from None
    except Exception as exc:
        raise RuntimeError("GeoCLIP image inference failed.") from exc

    return PredictionResult(
        model_name=_MODEL_NAME,
        model_version=_MODEL_VERSION,
        prediction={"task": "image_to_gps", "predictions": predictions},
        confidence=predictions[0]["probability"],
    )


def _predict_gps(
    loaded: _LoadedGeoCLIP, features: Mapping[str, object]
) -> PredictionResult:
    from torch import Tensor, float32, isfinite, no_grad, tensor

    points = _parse_points(features.get("gps_data"))
    try:
        with no_grad():
            native = loaded.location_encoder(
                tensor(points, dtype=float32, device=loaded.device)
            )
        if (
            not isinstance(native, Tensor)
            or not native.is_floating_point()
            or native.ndim != 2
            or native.shape[0] != len(points)
            or not 1 <= native.shape[1] <= _MAX_EMBEDDING_WIDTH
            or not isfinite(native).all()
        ):
            raise ValueError(
                "GeoCLIP location encoder returned invalid embeddings."
            )
        embeddings = _float_rows(native.detach().cpu())
    except Exception as exc:
        raise RuntimeError("GeoCLIP GPS embedding generation failed.") from exc

    return PredictionResult(
        model_name=_MODEL_NAME,
        model_version=_MODEL_VERSION,
        prediction={
            "task": "gps_to_embedding",
            "embeddings": embeddings,
            "shape": [len(points), native.shape[1]],
        },
        confidence=1.0,
    )


class GeoCLIPModel(BaseModel):
    """Pluggable GeoCLIP model supporting image geo-localization and worldwide GPS embeddings."""

    def __init__(self) -> None:
        self._loaded: _LoadedGeoCLIP | None = None

    def meta(self) -> ModelMeta:
        """Return the immutable identity of this model."""
        return ModelMeta(
            name=_MODEL_NAME,
            version=_MODEL_VERSION,
            description=(
                "GeoCLIP: Clip-Inspired Alignment between Locations and Images "
                "for Effective Worldwide Geo-localization and GPS Embeddings."
            ),
            tags={
                "domain": "multimodal",
                "backend": "pytorch",
                "framework": "geoclip",
                "task": "geo-localization",
            },
        )

    def load(self, artifact_path: str, device: str = "auto") -> None:
        """Publish both native encoders after initialization succeeds.

        The installed GeoCLIP package owns its pretrained weights. Repeating
        the load on the selected device reuses the ready pair.

        Raises:
            ValueError: The device name is unsupported.
            ModelLoadError: Dependencies, artifact preparation, or either encoder failed.
        """
        try:
            import torch

            backend = import_module("geoclip")
        except ImportError as exc:
            raise ModelLoadError(
                _MODEL_NAME, "Torch or GeoCLIP is unavailable."
            ) from exc
        if not isinstance(backend, _GeoCLIP):
            raise ModelLoadError(
                _MODEL_NAME, "GeoCLIP does not expose the expected encoders."
            )

        resolved_device = self._resolve_device(
            device,
            cuda_available=torch.cuda.is_available(),
            mps_available=torch.backends.mps.is_available(),
        )
        loaded = self._loaded
        if loaded is not None and loaded.device == resolved_device:
            return

        try:
            Path(artifact_path).mkdir(parents=True, exist_ok=True)
            image_locator = backend.GeoCLIP()
            location_encoder = backend.LocationEncoder()
            if not isinstance(image_locator, _ImageLocator) or not isinstance(
                location_encoder, _LocationEncoder
            ):
                raise TypeError("GeoCLIP returned invalid encoders.")

            gallery = image_locator.gps_gallery
            if (
                not isinstance(gallery, torch.Tensor)
                or gallery.ndim != 2
                or gallery.shape[1] != 2
                or not 1 <= gallery.shape[0] <= _MAX_GALLERY_POINTS
            ):
                raise ValueError(
                    "GeoCLIP gallery has invalid coordinate dimensions."
                )
            for encoder in (image_locator, location_encoder):
                encoder.to(resolved_device)
                encoder.eval()
        except Exception as exc:
            raise ModelLoadError(
                _MODEL_NAME, "Failed to initialize GeoCLIP encoders."
            ) from exc

        self._loaded = _LoadedGeoCLIP(
            image_locator, location_encoder, resolved_device, gallery.shape[0]
        )
        logger.info(
            "model_loaded", model_name=_MODEL_NAME, device=resolved_device
        )

    def download(self, target_path: str) -> None:
        """Create a small artifact manifest for GeoCLIP bootstrap flows."""
        try:
            root = Path(target_path)
            root.mkdir(parents=True, exist_ok=True)
            manifest_path = root / "artifact_manifest.json"
            manifest_path.write_text(
                json.dumps(
                    {
                        "model_name": _MODEL_NAME,
                        "version": _MODEL_VERSION,
                        "note": (
                            "GeoCLIP resolves its pretrained weights at runtime "
                            "through the installed package."
                        ),
                    },
                    indent=2,
                    sort_keys=True,
                )
                + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            raise ModelLoadError(
                _MODEL_NAME, "Cannot write the GeoCLIP manifest."
            ) from exc

    def cleanup(self) -> None:
        """Remove readiness while in-flight calls retain their encoder pair."""
        loaded = self._loaded
        self._loaded = None
        if loaded is None:
            return

        if loaded.device == "cuda":
            del loaded

            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        logger.info("model_cleaned_up", model_name=_MODEL_NAME)

    def predict(self, request: PredictionRequest) -> PredictionResult:
        """Locate an authorized local image or embed a bounded batch of GPS pairs.

        The caller supplies and authorizes the local image path. Native inference
        is synchronous and the input file is closed when the call exits.

        Raises:
            ModelLoadError: The encoder pair is unavailable.
            SchemaValidationError: The task or request features are invalid.
            FileNotFoundError: The image path does not exist.
            RuntimeError: Native execution or output validation failed.
        """
        loaded = self._loaded
        if loaded is None:
            raise ModelLoadError(
                _MODEL_NAME,
                "Model components are uninitialized. Call load() first.",
            )

        task = request.features.get("task", "image_to_gps")
        if isinstance(task, str):
            if task == "image_to_gps":
                return _predict_image(loaded, request.features)
            if task == "gps_to_embedding":
                return _predict_gps(loaded, request.features)
        raise SchemaValidationError(
            _MODEL_NAME,
            ["Choose 'image_to_gps' or 'gps_to_embedding' for 'task'."],
        )

    def input_schema(self) -> ModelSchema:
        """Return a JSON Schema dict describing expected input features."""
        point: ModelSchema = {
            "type": "array",
            "minItems": 2,
            "maxItems": 2,
            "prefixItems": [
                {"type": "number", "minimum": -90, "maximum": 90},
                {"type": "number", "minimum": -180, "maximum": 180},
            ],
        }
        return {
            "type": "object",
            "properties": {
                "task": {
                    "type": "string",
                    "enum": ["image_to_gps", "gps_to_embedding"],
                    "default": "image_to_gps",
                },
                "image_path": {
                    "type": "string",
                    "description": "Authorized local image file (required for image_to_gps).",
                },
                "top_k": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": _MAX_GALLERY_POINTS,
                    "default": 5,
                    "description": "Number of top GPS coordinates to return.",
                },
                "gps_data": {
                    "description": "One [latitude, longitude] pair or a bounded batch.",
                    "anyOf": [
                        point,
                        {
                            "type": "array",
                            "minItems": 1,
                            "maxItems": _MAX_GPS_BATCH,
                            "items": point,
                        },
                    ],
                },
            },
            "required": [],
        }

    def output_schema(self) -> ModelSchema:
        """Return a JSON Schema dict describing the prediction output."""
        return {
            "type": "object",
            "properties": {
                "task": {"type": "string"},
                "predictions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "latitude": {"type": "number"},
                            "longitude": {"type": "number"},
                            "probability": {"type": "number"},
                        },
                        "required": ["latitude", "longitude", "probability"],
                    },
                },
                "embeddings": {
                    "type": "array",
                    "items": {"type": "array", "items": {"type": "number"}},
                },
                "shape": {"type": "array", "items": {"type": "integer"}},
            },
            "required": ["task"],
        }

    @staticmethod
    def _resolve_device(
        requested: str, *, cuda_available: bool, mps_available: bool
    ) -> _Device:
        """Prefer available CUDA then MPS, with CPU fallback."""
        normalized = requested.lower()
        if normalized == "auto":
            if cuda_available:
                return "cuda"
            if mps_available:
                return "mps"
            return "cpu"
        if normalized == "cuda":
            return "cuda" if cuda_available else "cpu"
        if normalized == "mps":
            return "mps" if mps_available else "cpu"
        if normalized == "cpu":
            return "cpu"
        raise ValueError("Unsupported GeoCLIP device.")
