"""Shared data processing and serialization mapping helpers."""

from __future__ import annotations

import json
import math
from pathlib import PurePosixPath
from typing import TypeIs, cast

import cv2
import numpy as np
import structlog
from numpy.typing import NDArray
from pydantic import JsonValue, TypeAdapter

logger = structlog.get_logger(__name__)
_JSON_VALUE: TypeAdapter[JsonValue] = TypeAdapter(JsonValue)
_SOURCE_OBJECT = TypeAdapter(dict[str, JsonValue])


def source_metadata(payload: object) -> dict[str, JsonValue]:
    """Only explicit source descriptors may enter a queryable evidence index."""
    if not isinstance(payload, dict) or not isinstance(
        payload.get("metadata"), dict
    ):
        return {}
    metadata = payload["metadata"]
    allowed = {
        "source_kind",
        "account_id",
        "email_id",
        "message_id",
        "thread_id",
        "sender",
        "recipients",
        "subject",
        "date",
        "references",
        "reference",
        "message_reference",
        "thread_number",
        "name",
        "filename",
        "mime",
        "attachments",
    }
    result = _SOURCE_OBJECT.validate_python(
        {key: value for key, value in metadata.items() if key in allowed}
    )
    if len(json.dumps(result, ensure_ascii=False).encode()) > 32768:
        raise ValueError("Source metadata exceeds limit")
    return result


def _document_evidence(payload: object) -> list[dict[str, str]] | None:
    """Preserve explicit immutable document provenance without inferring identity from labels."""
    if not isinstance(payload, dict) or "document_evidence" not in payload:
        return None
    value = payload["document_evidence"]
    items = value if isinstance(value, list) else [value]
    if not 1 <= len(items) <= 16:
        raise ValueError("Invalid document evidence count")
    bindings: dict[tuple[str, str], dict[str, str]] = {}
    for evidence in items:
        if not isinstance(evidence, dict) or set(evidence) != {
            "source_id",
            "checksum",
        }:
            raise ValueError("Invalid document evidence binding")
        for key, size in (("source_id", 32), ("checksum", 64)):
            field = evidence[key]
            if (
                not isinstance(field, str)
                or len(field) != size
                or any(char not in "0123456789abcdef" for char in field)
            ):
                raise ValueError("Invalid document evidence identifier")
        bindings[(evidence["source_id"], evidence["checksum"])] = {
            "source_id": evidence["source_id"],
            "checksum": evidence["checksum"],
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
_IMAGE_EXTENSIONS = frozenset(
    ("bmp", "jpeg", "jpg", "png", "tif", "tiff", "webp")
)
_AUDIO_EXTENSIONS = frozenset(
    ("aac", "flac", "m4a", "mp3", "ogg", "opus", "wav")
)
_VIDEO_EXTENSIONS = frozenset(
    ("avi", "m4v", "mkv", "mov", "mp4", "mpeg", "webm")
)
_TEXT_EXTENSIONS = frozenset(
    ("csv", "json", "jsonl", "log", "md", "txt", "xml", "yaml", "yml")
)
_DOCUMENT_EXTENSIONS = frozenset(
    ("doc", "docx", "html", "pdf", "ppt", "pptx", "rtf", "xls", "xlsx")
)
_TEXT_PAYLOAD_KEYS = (
    "content",
    "text",
    "body",
    "transcript",
    "caption",
    "description",
)


def _pad_embedding_if_needed(
    vector: object, expected_dim: int = 1024
) -> list[float] | None:
    """Pads 1D numerical embeddings with zero elements to match target array dims.

    Args:
        vector: Input list or numeric array.
        expected_dim: Required fixed output array sizing.

    Returns:
        A padded list representation or None if input evaluates blank.
    """
    if vector is None:
        return None

    v_arr = np.asarray(vector, dtype=np.float32)
    if v_arr.ndim != 1:
        v_arr = v_arr.ravel()

    current_dim = v_arr.shape[0]
    if current_dim == expected_dim:
        return cast(list[float], v_arr.tolist())

    if current_dim < expected_dim:
        pad_size = expected_dim - current_dim
        padded = [float(value) for value in v_arr]
        padded.extend([0.0] * pad_size)
        return padded

    raise ValueError(
        f"Embedding dimension {current_dim} exceeds maximum allowed limit of {expected_dim}."
    )


def _get_vector_dimensions(postgres_config: object) -> int:
    """Extracts target vector dims attribute or falls back to system defaults."""
    raw_value = getattr(postgres_config, "vector_dimensions", 1024)
    try:
        dimensions = int(raw_value)
    except (TypeError, ValueError):
        logger.warning("invalid_vector_dimensions_config", value=raw_value)
        dimensions = 1024
    return max(dimensions, 1)


def _get_vector_search_timeout_s(postgres_config: object) -> float:
    """Transforms milliseconds timeout attribute into floating-point seconds."""
    raw_value = getattr(postgres_config, "vector_search_timeout_ms", 5000)
    try:
        timeout_ms = int(raw_value)
    except (TypeError, ValueError):
        timeout_ms = 5000
    return max(timeout_ms, 1) / 1000.0


def _get_param(params: object, name: str, default: object = None) -> object:
    """Extracts a variable parameter from an underlying dict context or model field."""
    if params is None:
        return default
    if isinstance(params, dict):
        return params.get(name, default)
    return getattr(params, name, default)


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
        if not isinstance(container, dict):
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
        if suffix in _IMAGE_EXTENSIONS:
            return "image"
        if suffix in _AUDIO_EXTENSIONS:
            return "audio"
        if suffix in _VIDEO_EXTENSIONS:
            return "video"
        if suffix in _TEXT_EXTENSIONS:
            return "text"
        if suffix in _DOCUMENT_EXTENSIONS:
            return "document"

    return default


def extract_inline_text(raw_payload: object) -> str | None:
    """Extracts inline plain text properties out of raw unstructured payloads."""
    if not isinstance(raw_payload, dict):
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
    """Checks that an object uses the canonical tenant-first raw partition."""
    components = tuple(part for part in key.split("/") if part)
    return len(components) >= 3 and components[:2] == (tenant_id, "raw")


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


def build_raw_data_record(
    *,
    record_id: object,
    storage_path: object,
    raw_payload: object,
    metadata: object,
    content: object,
    modality: str,
    mime_type: str | None,
) -> dict[str, object]:
    """Constructs a consolidated payload envelope configuration."""
    return {
        "record_id": record_id,
        "storage_path": storage_path,
        "modality": modality,
        "mime_type": mime_type,
        "data": content,
        "metadata": metadata if isinstance(metadata, dict) else {},
        "raw_payload": raw_payload if isinstance(raw_payload, dict) else {},
    }


def _is_numeric_embedding(value: object) -> bool:
    """Verifies if an object is a populated one-dimensional numeric sequence."""
    if isinstance(value, np.ndarray):
        return value.ndim in (1, 2) and value.size > 0
    if not isinstance(value, (list, tuple)) or not value:
        return False
    return all(
        isinstance(item, (int, float, np.integer, np.floating))
        for item in value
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

    Keep face-specific metadata when the model provides face records.
    Otherwise inherit evidence from containing nodes in depth-first order.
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


def _build_state_value(
    item: dict[str, object],
    *,
    modality: str,
    model_name: str,
    event_id: str,
) -> dict[str, JsonValue]:
    """Generates a sanitized state object mapping metrics of extracted entities."""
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
    if isinstance(spatial, dict):
        latitude = spatial.get("latitude")
        longitude = spatial.get("longitude")
        accuracy = spatial.get("accuracy_meters")
        if isinstance(latitude, (int, float)) and isinstance(
            longitude, (int, float)
        ):
            state_value["lat"] = float(latitude)
            state_value["lon"] = float(longitude)
        if isinstance(accuracy, (int, float)):
            state_value["accuracy_meters"] = float(accuracy)
    metadata = item.get("metadata")
    if isinstance(metadata, dict) and metadata:
        state_value["metadata"] = _JSON_VALUE.validate_python(metadata)
    evidence = item.get("scalar_evidence")
    if isinstance(evidence, dict) and 0 < len(evidence) <= 16:
        bounded = {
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
