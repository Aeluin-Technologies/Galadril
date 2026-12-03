"""Face recognition model powered by InsightFace (Buffalo)."""

from __future__ import annotations

import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum, unique
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Protocol, TypedDict, TypeIs, runtime_checkable
from zipfile import ZipFile

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel as BoundaryModel
from pydantic import (
    ConfigDict,
    Field,
    FiniteFloat,
    TypeAdapter,
    ValidationError,
    field_validator,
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
from galadril_inference.models.base import BaseModel
from galadril_inference.models.runtime import resolve_providers

logger = get_logger(__name__)

_MODEL_NAME = "face_recognition"
_MODEL_VERSION = "1.0.0"
_MODEL_PACK = "buffalo_l"
_MODEL_ARCHIVE_URL = "https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip"


@unique
class FaceAction(StrEnum):
    """Supported inference actions for the face recognition model."""

    DETECT = "detect"
    EMBED = "embed"


@dataclass(frozen=True, slots=True)
class DetectedFace:
    """A single face detected in an image."""

    bbox: list[float]
    keypoints: list[list[float]]
    confidence: float
    embedding: list[float] | None = None


type _Image = NDArray[np.uint8] | NDArray[np.float32]
type _Geometry = NDArray[np.float32] | NDArray[np.float64]


@runtime_checkable
class _Analysis(Protocol):
    """Native operations used by this wrapper after constructor validation."""

    @property
    def models(self) -> Mapping[str, object]: ...

    def prepare(self, *, ctx_id: int, det_size: tuple[int, int]) -> None: ...

    def get(self, image: _Image, /) -> object: ...


@runtime_checkable
class _InsightFace(Protocol):
    def FaceAnalysis(
        self,
        *,
        name: str,
        root: str,
        allowed_modules: list[str],
        providers: list[str],
    ) -> object: ...


@runtime_checkable
class _OnnxRuntime(Protocol):
    def get_available_providers(self) -> Sequence[str]: ...


def _is_array(value: object) -> TypeIs[NDArray[np.generic]]:
    return isinstance(value, np.ndarray)


def _is_image_dtype(value: NDArray[np.generic]) -> TypeIs[_Image]:
    return value.dtype in (np.dtype(np.uint8), np.dtype(np.float32))


class _RequestFeatures(BoundaryModel):
    """Validate the caller-owned BGR image before it enters the native runtime."""

    model_config = ConfigDict(arbitrary_types_allowed=True, strict=True)

    action: FaceAction
    image: _Image

    @field_validator("action", mode="before")
    @classmethod
    def _parse_action(cls, value: object) -> FaceAction:
        if not isinstance(value, str):
            raise ValueError("Action must be 'detect' or 'embed'.")
        try:
            return FaceAction(value)
        except ValueError:
            raise ValueError("Action must be 'detect' or 'embed'.") from None

    @field_validator("image", mode="before")
    @classmethod
    def _parse_image(cls, value: object) -> _Image:
        if not _is_array(value) or not _is_image_dtype(value):
            raise ValueError("Image must be a uint8 or float32 NumPy array.")
        if value.ndim != 3 or value.shape[2:] != (3,) or not value.size:
            raise ValueError(
                "Image must have nonempty shape (height, width, 3)."
            )
        if value.dtype == np.dtype(np.float32) and not np.isfinite(value).all():
            raise ValueError("Image channels must contain finite values.")
        return value


def _is_native_geometry(value: NDArray[np.generic]) -> TypeIs[_Geometry]:
    return value.dtype in (np.dtype(np.float32), np.dtype(np.float64))


def _finite_geometry(value: object) -> _Geometry:
    """Normalize native numeric arrays for finite JSON projection."""
    if not _is_array(value) or not (
        np.issubdtype(value.dtype, np.integer)
        or np.issubdtype(value.dtype, np.floating)
    ):
        raise ValueError("Expected a real numeric NumPy array.")
    numbers = (
        value
        if _is_native_geometry(value)
        else value.astype(np.float64, copy=False)
    )
    if not np.isfinite(numbers).all():
        raise ValueError("All coordinates must be finite.")
    return numbers


class _NativeObservation(BoundaryModel):
    model_config = ConfigDict(from_attributes=True, strict=True)

    bbox: list[float]
    det_score: Annotated[FiniteFloat, Field(ge=0, le=1)]

    @field_validator("bbox", mode="before")
    @classmethod
    def _parse_bbox(cls, value: object) -> list[float]:
        numbers = _finite_geometry(value)
        if numbers.shape != (4,):
            raise ValueError("A bounding box must contain four coordinates.")
        return [float(number) for number in numbers.flat]


class _NativeDetection(_NativeObservation):
    kps: list[list[float]] | None = None

    @field_validator("kps", mode="before")
    @classmethod
    def _parse_keypoints(cls, value: object) -> list[list[float]] | None:
        if value is None:
            return None
        numbers = _finite_geometry(value)
        if numbers.ndim != 2 or numbers.shape[1:] != (2,):
            raise ValueError("Each facial keypoint must have two coordinates.")
        components = iter(numbers.flat)
        return [
            [float(x), float(y)]
            for x, y in zip(components, components, strict=True)
        ]


class _NativeEmbedding(_NativeObservation):
    embedding: list[float] | None = None

    @field_validator("embedding", mode="before")
    @classmethod
    def _parse_embedding(cls, value: object) -> list[float] | None:
        if value is None:
            return None
        numbers = _finite_geometry(value)
        if numbers.ndim != 1 or not numbers.size:
            raise ValueError("An embedding must be a nonempty vector.")
        return [float(number) for number in numbers.flat]


class _GeometryResult(TypedDict):
    bbox: list[float]
    confidence: float


class _DetectionResult(_GeometryResult):
    keypoints: list[list[float]]


class _EmbeddingResult(_GeometryResult):
    embedding: list[float] | None
    embedding_dim: int


_DETECTIONS: TypeAdapter[list[_NativeDetection]] = TypeAdapter(
    list[_NativeDetection]
)
_EMBEDDINGS: TypeAdapter[list[_NativeEmbedding]] = TypeAdapter(
    list[_NativeEmbedding]
)


def _schema_error(error: ValidationError) -> SchemaValidationError:
    return SchemaValidationError(
        _MODEL_NAME,
        [
            f"{'.'.join(map(str, issue['loc']))}: {issue['msg']}"
            for issue in error.errors(
                include_url=False, include_input=False, include_context=False
            )
        ],
    )


def _publish_model_pack(staging: Path, destination: Path) -> None:
    """Publish a new cache directory or refresh existing members atomically per file."""
    try:
        staging.rename(destination)
        return
    except OSError:
        if not destination.is_dir():
            raise

    for member in staging.rglob("*"):
        target = destination / member.relative_to(staging)
        if member.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            member.replace(target)


class FaceRecognitionModel(BaseModel):
    """InsightFace-based face recognition model."""

    def __init__(self) -> None:
        """Initialize the wrapper without a prepared backend."""
        self._app: _Analysis | None = None

    def meta(self) -> ModelMeta:
        """Return the immutable model identity and artifact pack name."""
        return ModelMeta(
            name=_MODEL_NAME,
            version=_MODEL_VERSION,
            description=(
                "Face detection, embedding, and recognition via InsightFace."
            ),
            tags={
                "domain": "vision",
                "backend": "insightface",
                "model_pack": _MODEL_PACK,
            },
        )

    def download(self, target_path: str) -> None:
        """Stage a downloaded model pack before installing its cache files.

        Raises:
            ModelLoadError: The model pack could not be downloaded or installed.
        """
        models = Path(target_path) / ".insightface" / "models"
        logger.info(
            "downloading_upstream_model_artifacts",
            model_name=_MODEL_NAME,
            model_pack=_MODEL_PACK,
        )

        try:
            models.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(
                prefix="face-model-", dir=models
            ) as directory:
                work = Path(directory)
                archive_path = work / "model.zip"
                staging = work / _MODEL_PACK
                urllib.request.urlretrieve(_MODEL_ARCHIVE_URL, archive_path)
                with ZipFile(archive_path) as archive:
                    archive.extractall(staging)
                if not any(model.is_file() for model in staging.glob("*.onnx")):
                    raise ValueError(
                        "The model archive does not contain ONNX files."
                    )
                _publish_model_pack(staging, models / _MODEL_PACK)
        except Exception as exc:
            raise ModelLoadError(
                _MODEL_NAME,
                "InsightFace model artifacts could not be downloaded or installed.",
            ) from exc

        logger.info(
            "upstream_model_artifacts_downloaded_and_extracted",
            model_name=_MODEL_NAME,
            model_pack=_MODEL_PACK,
        )

    def load(self, artifact_path: str, device: str = "auto") -> None:
        """Prepare the InsightFace backend before making it available to callers.

        Raises:
            ModelLoadError: The native runtime is missing or cannot prepare the model.
                A previously prepared backend remains available after failure.
        """
        try:
            insightface = import_module("insightface.app")
            runtime = import_module("onnxruntime")
        except ImportError as exc:
            raise ModelLoadError(
                _MODEL_NAME,
                "InsightFace and ONNX Runtime are required to load the model.",
            ) from exc

        try:
            if not isinstance(insightface, _InsightFace) or not isinstance(
                runtime, _OnnxRuntime
            ):
                raise TypeError(
                    "FaceAnalysis or ONNX provider discovery is unavailable."
                )

            root = self._resolve_artifact_root(artifact_path)
            providers = resolve_providers(
                runtime.get_available_providers(), device
            )
            app = insightface.FaceAnalysis(
                name=_MODEL_PACK,
                root=str(root),
                allowed_modules=["detection", "recognition"],
                providers=list(providers),
            )
            if not isinstance(app, _Analysis):
                raise TypeError(
                    "InsightFace did not create an analysis backend."
                )

            ctx_id = -1 if providers == ("CPUExecutionProvider",) else 0
            app.prepare(ctx_id=ctx_id, det_size=(640, 640))
            model_count = len(app.models)
        except Exception as exc:
            raise ModelLoadError(
                _MODEL_NAME,
                "InsightFace could not prepare the requested model pack.",
            ) from exc

        self._app = app
        logger.info(
            "model_loaded",
            model_count=model_count,
            model_name=_MODEL_NAME,
            providers=providers,
        )

    def cleanup(self) -> None:
        """Detach the backend and let active calls release their own references."""
        self._app = None
        logger.info("model_cleaned_up", model_name=_MODEL_NAME)

    def predict(self, request: PredictionRequest) -> PredictionResult:
        """Run one detection or embedding prediction through the selected backend.

        The caller keeps the image stable while inference reads it. One
        prepared backend remains referenced throughout the prediction.

        Raises:
            ModelLoadError: No backend has been loaded.
            SchemaValidationError: The request or native output is invalid.
        """
        app = self._app
        if app is None:
            raise ModelLoadError(
                _MODEL_NAME,
                "Model is not loaded. Call load() before predict().",
            )

        try:
            features = _RequestFeatures.model_validate(dict(request.features))
            native = app.get(features.image)
            if features.action is FaceAction.DETECT:
                rows = _DETECTIONS.validate_python(native, strict=True)
                detections: list[_DetectionResult] = [
                    {
                        "bbox": row.bbox,
                        "confidence": row.det_score,
                        "keypoints": row.kps if row.kps is not None else [],
                    }
                    for row in rows
                ]
                return self._build_result(detections)

            rows_with_embeddings = _EMBEDDINGS.validate_python(
                native, strict=True
            )
            embeddings: list[_EmbeddingResult] = [
                {
                    "bbox": row.bbox,
                    "confidence": row.det_score,
                    "embedding": row.embedding,
                    "embedding_dim": len(row.embedding)
                    if row.embedding is not None
                    else 0,
                }
                for row in rows_with_embeddings
            ]
            return self._build_result(embeddings)
        except ValidationError as exc:
            raise _schema_error(exc) from None

    @staticmethod
    def _build_result(
        faces: Sequence[_DetectionResult | _EmbeddingResult],
    ) -> PredictionResult:
        average = (
            sum(face["confidence"] for face in faces) / len(faces)
            if faces
            else 0.0
        )
        return PredictionResult(
            model_name=_MODEL_NAME,
            model_version=_MODEL_VERSION,
            prediction={"faces_count": len(faces), "faces": faces},
            confidence=round(average, 6),
        )

    def input_schema(self) -> ModelSchema:
        """Describe the caller action and image format."""
        return {
            "type": "object",
            "required": ["action", "image"],
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [a.value for a in FaceAction],
                    "description": "The inference action to perform.",
                },
                "image": {
                    "type": "ndarray",
                    "description": "Nonempty BGR NumPy array with shape (H, W, 3) and dtype uint8 or finite float32.",
                },
            },
        }

    def output_schema(self) -> ModelSchema:
        """Describe finite facial geometry and optional embeddings."""
        return {
            "type": "object",
            "properties": {
                "faces_count": {"type": "integer"},
                "faces": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "bbox": {
                                "type": "array",
                                "items": {"type": "number"},
                            },
                            "keypoints": {
                                "type": "array",
                                "items": {
                                    "type": "array",
                                    "items": {"type": "number"},
                                },
                            },
                            "confidence": {"type": "number"},
                            "embedding": {
                                "type": ["array", "null"],
                                "items": {"type": "number"},
                            },
                            "embedding_dim": {"type": "integer", "minimum": 0},
                        },
                    },
                },
            },
        }

    @staticmethod
    def _resolve_artifact_root(artifact_path: str) -> Path:
        """Resolve the InsightFace cache root from a versioned artifact path."""
        base_path = Path(artifact_path)
        insightface_root = base_path / ".insightface"

        if (insightface_root / "models" / _MODEL_PACK).is_dir():
            return insightface_root
        if (base_path / "models" / _MODEL_PACK).is_dir():
            return base_path
        if insightface_root.exists():
            return insightface_root
        return base_path
