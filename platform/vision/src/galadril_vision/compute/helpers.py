"""Shared data processing and serialization mapping helpers."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Sequence
from pathlib import PurePosixPath
from sys import float_info
from typing import Protocol, TypedDict, TypeGuard, TypeIs, cast

import cv2
import numpy as np
from numpy.typing import NDArray
from pydantic import JsonValue, TypeAdapter
from structlog.stdlib import get_logger

logger = get_logger(__name__)
_JSON_VALUE: TypeAdapter[JsonValue] = TypeAdapter(JsonValue)
_SOURCE_OBJECT = TypeAdapter(dict[str, JsonValue])
_DOCUMENT_SOURCE_ID = re.compile(r"[0-9a-f]{32}")
_DOCUMENT_CHECKSUM = re.compile(r"[0-9a-f]{64}")


def source_metadata(payload: object) -> dict[str, JsonValue]:
    """Project only explicit descriptors into the queryable evidence index."""
    if not _is_object_dict(payload):
        return {}
    metadata = payload.get("metadata")
    if not _is_object_dict(metadata):
        return {}

    allowed = {"source_kind", "name", "filename", "mime"}
    result = _SOURCE_OBJECT.validate_python(
        {key: value for key, value in metadata.items() if key in allowed}
    )
    projection = metadata.get("evidence_v1")
    if projection is not None:
        descriptors = _SOURCE_OBJECT.validate_python(projection, strict=True)
        for key in ("title", "originator", "correlation_id", "occurred_at"):
            value = descriptors.get(key)
            if value is not None:
                if not isinstance(value, str) or len(value) > 1024:
                    raise ValueError("Invalid evidence descriptor")
                result[key] = value
        participants = descriptors.get("participants")
        if participants is not None:
            if (
                not isinstance(participants, list)
                or len(participants) > 100
                or not all(
                    isinstance(item, str) and len(item) <= 320
                    for item in participants
                )
            ):
                raise ValueError("Invalid evidence participants")
            result["participants"] = participants
    if len(json.dumps(result, ensure_ascii=False).encode()) > 32768:
        raise ValueError("Source metadata exceeds limit")
    return result


class _DocumentEvidence(TypedDict):
    source_id: str
    checksum: str


def document_evidence(payload: object) -> list[_DocumentEvidence] | None:
    """Preserve exact document provenance supplied by the source.

    Args:
        payload: Source object with an optional binding or list of bindings.

    Returns:
        Unique source and checksum pairs in source order, or None when no
        document evidence was supplied.

    Raises:
        ValueError: If the evidence count, binding fields, or lowercase
            hexadecimal identifiers are invalid.
    """
    if not _is_object_dict(payload) or "document_evidence" not in payload:
        return None
    value = payload["document_evidence"]
    items = value if _is_object_list(value) else [value]
    if not 1 <= len(items) <= 16:
        raise ValueError("Invalid document evidence count")

    bindings: dict[tuple[str, str], _DocumentEvidence] = {}
    for item in items:
        if not _is_object_dict(item) or item.keys() != {
            "source_id",
            "checksum",
        }:
            raise ValueError("Invalid document evidence binding")
        source_id, checksum = item["source_id"], item["checksum"]
        if (
            not isinstance(source_id, str)
            or not isinstance(checksum, str)
            or _DOCUMENT_SOURCE_ID.fullmatch(source_id) is None
            or _DOCUMENT_CHECKSUM.fullmatch(checksum) is None
        ):
            raise ValueError("Invalid document evidence identifier")
        bindings[(source_id, checksum)] = {
            "source_id": source_id,
            "checksum": checksum,
        }
    return list(bindings.values())


_EMBEDDING_KEYS = ("embedding", "embeddings", "vector", "features")
_METADATA_KEYS = frozenset(
    (
        "gol_symbol_key",
        "gol_value",
        "bbox",
        "confidence",
        "label",
        "model_name",
        "model_version",
        "mime_type",
        "modality",
        "source_field",
        "raw_modality",
        "scalar_evidence",
    )
)
_MODEL_ARTIFACT_EXTENSIONS = frozenset(
    ("bin", "joblib", "model", "onnx", "pkl", "pt", "pth", "safetensors")
)
_MODALITY_BY_EXTENSION = {
    extension: modality
    for modality, extensions in (
        ("image", ("bmp", "jpeg", "jpg", "png", "tif", "tiff", "webp")),
        ("audio", ("aac", "flac", "m4a", "mp3", "ogg", "opus", "wav")),
        ("video", ("avi", "m4v", "mkv", "mov", "mp4", "mpeg", "webm")),
        (
            "text",
            ("csv", "json", "jsonl", "log", "md", "txt", "xml", "yaml", "yml"),
        ),
        (
            "document",
            ("doc", "docx", "html", "pdf", "ppt", "pptx", "rtf", "xls", "xlsx"),
        ),
    )
    for extension in extensions
}
_TEXT_PAYLOAD_KEYS = (
    "content",
    "text",
    "body",
    "transcript",
    "caption",
    "description",
)


class _ArrayDimensions(Protocol):
    """NumPy array metadata available before vector conversion."""

    @property
    def size(self) -> int: ...

    @property
    def dtype(self) -> object: ...


def _is_numpy_array(value: object) -> TypeGuard[_ArrayDimensions]:
    """Read array dimensions and dtype without assuming a scalar representation."""
    return isinstance(value, np.ndarray)


def _check_embedding_dimension(current_dim: int, expected_dim: int) -> None:
    """Reject vectors larger than the target storage dimension."""
    if current_dim > expected_dim:
        raise ValueError(
            f"Embedding dimension {current_dim} exceeds maximum allowed limit of {expected_dim}."
        )


def pad_embedding_if_needed(
    vector: object, expected_dim: int = 1024
) -> list[float] | None:
    """Align a finite model embedding to the PostgreSQL vector dimension.

    Reject oversized NumPy arrays before conversion can allocate a new buffer.

    Args:
        vector: Input list or numeric array in model component order.
        expected_dim: Required output dimension.

    Returns:
        Flattened float32 components with trailing zeroes, or None for absent input.

    Raises:
        ValueError: The input cannot form a finite float32 vector of the target size.
    """
    if vector is None:
        return None

    source_array = vector if _is_numpy_array(vector) else None
    if source_array is not None:
        _check_embedding_dimension(source_array.size, expected_dim)

    try:
        if source_array is not None and source_array.dtype == np.float32:
            components = np.asarray(vector, dtype=np.float32)
        else:
            with np.errstate(over="raise"):
                components = np.asarray(vector, dtype=np.float32)
    except (FloatingPointError, OverflowError):
        raise ValueError(
            "Embedding must contain finite float32 values"
        ) from None

    current_dim = components.size
    if source_array is None:
        _check_embedding_dimension(current_dim, expected_dim)
    if not np.isfinite(components).all():
        raise ValueError("Embedding must contain finite float32 values")

    if components.ndim != 1:
        components = components.ravel()
    aligned = cast(list[float], components.tolist())
    if current_dim < expected_dim:
        aligned.extend([0.0] * (expected_dim - current_dim))

    return aligned


def vector_dimensions(postgres_config: object) -> int:
    """Extracts target vector dims attribute or falls back to system defaults."""
    raw_value = getattr(postgres_config, "vector_dimensions", 1024)
    try:
        dimensions = int(raw_value)
    except (TypeError, ValueError):
        logger.warning("invalid_vector_dimensions_config", value=raw_value)
        dimensions = 1024
    return max(dimensions, 1)


def vector_search_timeout_seconds(postgres_config: object) -> float:
    """Transforms milliseconds timeout attribute into floating-point seconds."""
    raw_value = getattr(postgres_config, "vector_search_timeout_ms", 5000)
    try:
        timeout_ms = int(raw_value)
    except (TypeError, ValueError):
        timeout_ms = 5000
    return max(timeout_ms, 1) / 1000.0


def _normalize_model_key(value: object, default: str = "default") -> str:
    """Normalizes model identifiers down to clean uniform alphanumeric tokens."""
    raw_value = value if isinstance(value, str) else default
    model_key = raw_value.strip().lower()
    if not model_key:
        model_key = default
    name = model_key.rsplit("/", 1)[-1]
    parts = name.rsplit(".", 1)
    if len(parts) == 2 and parts[1] in _MODEL_ARTIFACT_EXTENSIONS:
        return parts[0]
    return parts[-1]


def _normalize_data_modality(value: object, default: str = "data") -> str:
    """Cleans and sanitizes data modality key names."""
    raw_value = value if isinstance(value, str) else default
    modality = raw_value.strip().lower()
    return modality or default


def infer_raw_modality(
    storage_path: object,
    raw_payload: object,
    metadata: object,
    default: str = "data",
) -> str:
    """Deduces modality grouping context via metadata entries or target file extensions."""
    for container in (metadata, raw_payload):
        if not _is_object_dict(container):
            continue
        for key in (
            "modality",
            "input_type",
            "data_type",
            "media_type",
            "type",
        ):
            value = container.get(key)
            if isinstance(value, str) and value.strip():
                return _normalize_data_modality(value)
        mime_type = container.get("mime_type") or container.get("content_type")
        if isinstance(mime_type, str) and "/" in mime_type:
            return _normalize_data_modality(mime_type.split("/", 1)[0])

    if isinstance(storage_path, str) and storage_path:
        suffix = PurePosixPath(storage_path).suffix.lower().lstrip(".")
        return _MODALITY_BY_EXTENSION.get(suffix, default)

    return default


def extract_inline_text(raw_payload: object) -> str | None:
    """Extracts inline plain text properties out of raw unstructured payloads."""
    if not _is_object_dict(raw_payload):
        return None
    for key in _TEXT_PAYLOAD_KEYS:
        value = raw_payload.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def resolve_raw_storage_location(
    storage_path: str, bucket: str, prefix: str
) -> tuple[str, str]:
    """Splits absolute cloud URIs or resolves path strings against an explicit base location."""
    if storage_path.startswith("s3://"):
        parts = storage_path[5:].split("/", 1)
        return parts[0], parts[1] if len(parts) > 1 else ""
    return bucket, f"{prefix}/{storage_path}".strip("/")


def is_tenant_raw_key(key: str, tenant_id: str) -> bool:
    """Check the tenant and partition on the exact key sent to object storage."""
    key_tenant, _, remainder = key.partition("/")
    if not key_tenant or key_tenant != tenant_id:
        return False

    namespace, _, object_path = remainder.partition("/")
    return (
        namespace == "raw"
        and bool(object_path)
        and not object_path.startswith("/")
        and not object_path.endswith("/")
        and "//" not in object_path
    )


def decode_raw_content(
    content: bytes,
    modality: str,
    mime_type: str | None,
    record_id: object,
) -> bytes | str | NDArray[np.uint8] | None:
    """Decodes raw byte arrays based on the verified input modality type."""
    if modality == "image" or (mime_type or "").startswith("image/"):
        nparr = np.frombuffer(content, np.uint8)
        image = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if image is None:
            logger.warning("image_decode_failed", record_id=record_id)
        return cast(NDArray[np.uint8] | None, image)
    if modality == "text" or (mime_type or "").startswith("text/"):
        return content.decode("utf-8", errors="replace")
    return content


class RawInferenceInput(TypedDict):
    """Decoded observation and source context passed to an inference engine."""

    record_id: object
    storage_path: object
    raw_payload: dict[object, object]
    metadata: dict[object, object]
    data: bytes | str | NDArray[np.uint8] | None
    modality: str
    mime_type: str | None


def build_raw_data_record(
    *,
    record_id: object,
    storage_path: object,
    raw_payload: object,
    metadata: object,
    content: bytes | str | NDArray[np.uint8] | None,
    modality: str,
    mime_type: str | None,
) -> RawInferenceInput:
    """Keep decoded model input alongside its original source context."""
    return {
        "record_id": record_id,
        "storage_path": storage_path,
        "modality": modality,
        "mime_type": mime_type,
        "data": content,
        "metadata": metadata if _is_object_dict(metadata) else {},
        "raw_payload": raw_payload if _is_object_dict(raw_payload) else {},
    }


def _is_numeric_embedding(value: object) -> bool:
    """Verifies if an object is a populated one-dimensional numeric sequence."""
    if isinstance(value, np.ndarray):
        return value.ndim in (1, 2) and value.size > 0
    if not isinstance(value, (list, tuple)) or not value:
        return False
    return all(
        isinstance(item, (int, float, np.integer, np.floating))
        for item in cast(Sequence[object], value)
    )


def _is_object_dict(value: object) -> TypeIs[dict[object, object]]:
    return isinstance(value, dict)


def _is_object_list(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


def _extract_face_items(
    faces: object, model_key: str
) -> list[dict[str, object]]:
    """Own each face envelope so downstream resolution can add its evidence."""
    if not _is_object_list(faces):
        return []

    items: list[dict[str, object]] = []
    for face in faces:
        if _is_object_dict(face) and face.get("embedding") is not None:
            item = {
                key: value
                for key, value in face.items()
                if isinstance(key, str)
            }
            item.setdefault("model_name", model_key)
            items.append(item)

    return items


def _append_node_embeddings(
    node: dict[object, object],
    metadata: dict[str, object],
    items: list[dict[str, object]],
) -> None:
    # Vector order contributes to the observation identity on replay.
    for key in _EMBEDDING_KEYS:
        value = node.get(key)
        if _is_numeric_embedding(value):
            items.append({**metadata, "embedding": value})
        elif key == "embeddings" and _is_object_list(value):
            items.extend(
                {**metadata, "embedding": embedding}
                for embedding in value
                if _is_numeric_embedding(embedding)
            )


def extract_embedding_items(
    prediction: object, model_name: str
) -> list[dict[str, object]]:
    """Own ordered resolution envelopes while borrowing their model vectors.

    Every returned envelope carries a non-null embedding. Keep face metadata
    from explicit face records. Otherwise inherit evidence in depth-first order.
    """
    if not _is_object_dict(prediction):
        return []

    model_key = _normalize_model_key(model_name)
    faces = _extract_face_items(prediction.get("faces"), model_key)
    if faces:
        return faces

    extracted: list[dict[str, object]] = []

    def walk(node: object, inherited: dict[str, object]) -> None:
        if _is_object_dict(node):
            metadata = {
                **inherited,
                **{
                    key: node[key]
                    for key in _METADATA_KEYS
                    if key in node and key != "model_name"
                },
            }
            metadata["model_name"] = _normalize_model_key(
                node.get("model_name") or inherited["model_name"]
            )
            _append_node_embeddings(node, metadata, extracted)

            for key, value in node.items():
                if key not in _EMBEDDING_KEYS:
                    walk(value, metadata)
        elif _is_object_list(node) and not _is_numeric_embedding(node):
            for value in node:
                walk(value, inherited)

    walk(prediction, {"model_name": model_key})
    return extracted


def _bounded_spatial_value(
    value: object, minimum: float, maximum: float
) -> float | None:
    """Project a finite JSON number without treating booleans as measurements."""
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not minimum <= value <= maximum
    ):
        return None
    return float(value)


def build_state_value(
    item: dict[str, object],
    *,
    modality: str,
    model_name: str,
    event_id: str,
) -> dict[str, JsonValue]:
    """Projects model evidence into an entity state with JSON values.

    Args:
        item: Resolved entity evidence from one model result.
        modality: Normalized modality of the measurement.
        model_name: Model that produced the evidence.
        event_id: Observation identifier for the state.

    Returns:
        State fields with bounded scalar evidence. WGS84 coordinates are
        emitted together when both are valid. Nonnegative finite accuracy is
        retained independently.

    Raises:
        ValidationError: A selected field cannot be represented as JSON.
    """
    state_value: dict[str, JsonValue] = {
        "modality": modality,
        "model_name": model_name,
        "event_id": event_id,
    }
    for key in (
        "confidence",
        "bbox",
        "label",
        "model_version",
        "mime_type",
        "raw_modality",
        "source_field",
        "is_unknown",
        "resolution_action",
        "resolution_probability",
        "resolution_probabilities",
        "licorne_identity_id",
        "licorne_observation_id",
        "licorne_decision_id",
        "licorne_inference_id",
        "licorne_version",
        "licorne_created_identity",
        "licorne_iterations",
        "licorne_residual",
        "licorne_exact",
        "h3_cell",
    ):
        value = item.get(key)
        if value is not None:
            state_value[key] = _JSON_VALUE.validate_python(value)
    spatial = item.get("spatial")
    if _is_object_dict(spatial):
        latitude = _bounded_spatial_value(spatial.get("latitude"), -90.0, 90.0)
        longitude = _bounded_spatial_value(
            spatial.get("longitude"), -180.0, 180.0
        )
        if latitude is not None and longitude is not None:
            state_value["lat"] = latitude
            state_value["lon"] = longitude
        accuracy = _bounded_spatial_value(
            spatial.get("accuracy_meters"), 0.0, float_info.max
        )
        if accuracy is not None:
            state_value["accuracy_meters"] = accuracy

    metadata = item.get("metadata")
    if isinstance(metadata, dict) and metadata:
        state_value["metadata"] = _JSON_VALUE.validate_python(metadata)
    evidence = item.get("scalar_evidence")
    if _is_object_dict(evidence) and 0 < len(evidence) <= 16:
        bounded: dict[str, JsonValue] = {
            key: value
            for key, value in evidence.items()
            if isinstance(key, str)
            and 0 < len(key) <= 64
            and key.replace("_", "").isalnum()
            and isinstance(value, (int, float))
            and not isinstance(value, bool)
            and (isinstance(value, int) or math.isfinite(value))
        }
        if bounded:
            state_value["scalar_evidence"] = bounded
    return state_value
