"""Shared types for galadril-vision."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum, unique
from typing import Self
from uuid import uuid4

from galadril_ontology import (
    normalize_tenant_id as normalize_tenant_id,
)
from galadril_ontology import require_same_tenant as require_same_tenant
from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from galadril_vision.common.eskg import GolReference

_MODEL_ARTIFACT_EXTENSIONS = frozenset(
    ("bin", "joblib", "model", "onnx", "pkl", "pt", "pth", "safetensors")
)


def _generate_id() -> str:
    return uuid4().hex


@unique
class ProcessingStatus(StrEnum):
    """Status of record processing in the pipeline."""

    PENDING = "pending"
    PROCESSED = "processed"
    FAILED = "failed"


@unique
class EntityType(StrEnum):
    """Extractor classifications; these do not establish ontology membership."""

    PERSON = "Person"
    ORGANIZATION = "Organization"
    LOCATION = "Location"
    ACCOUNT = "Account"  # Financial account.
    DOCUMENT = "Document"
    VEHICLE = "Vehicle"
    BUILD = "Building"
    CONCEPT = "Concept"
    WEAPON = "Weapon"
    UNKNOWN = "Unknown"


@unique
class EventType(StrEnum):
    """Source event classifications, independent of the structural Event role."""

    OBSERVATION = "Observation"
    TRANSACTION = "Transaction"
    COMMUNICATION = "Communication"
    DOCUMENT_PUBLISHED = "DocumentPublished"

    @classmethod
    def from_str(cls, value: object) -> EventType:
        if not isinstance(value, str):
            return cls.OBSERVATION
        try:
            return cls(value)
        except ValueError:
            return cls.OBSERVATION


@unique
class EmbeddingModality(StrEnum):
    """Supported modalities for pgvectorscale."""

    FACE = "face"
    VOICE = "voice"
    IMAGE = "image"
    TEXT = "text"
    AUDIO = "audio"
    VIDEO = "video"
    DOCUMENT = "document"
    SPEECH = "speech"
    GEOLOCATION = "geolocation"
    TIMESERIES = "timeseries"
    TABULAR = "tabular"
    TRANSACTION = "transaction"
    POINT_CLOUD = "point_cloud"
    DEPTH = "depth"
    THERMAL = "thermal"
    RADAR = "radar"
    LIDAR = "lidar"
    BIOMETRIC = "biometric"
    SENSOR = "sensor"
    DATA = "data"


def normalize_embedding_modality(value: object) -> str:
    """Return the storage key used to partition embeddings by model."""
    if isinstance(value, EmbeddingModality):
        raw_value = value.value
    elif isinstance(value, str):
        raw_value = value
    else:
        raise ValueError("embedding modality must be a string")

    modality = raw_value.strip().lower()
    if not modality:
        raise ValueError("embedding modality is required")

    name = modality.rsplit("/", 1)[-1]
    parts = name.rsplit(".", 1)
    if len(parts) == 2 and parts[1] in _MODEL_ARTIFACT_EXTENSIONS:
        return parts[0]
    return parts[-1]


class EmbeddingProvenance(BaseModel):
    """The Registry space and the observed index encoder for one native vector."""

    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, hide_input_in_errors=True
    )

    embedding_profile: str = Field(pattern=r"^[a-f0-9]{64}$")
    embedding_execution_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    embedding_artifact_sha256: str | None = Field(
        default=None, pattern=r"^[a-f0-9]{64}$"
    )
    embedding_remote_identity_sha256: str | None = Field(
        default=None, pattern=r"^[a-f0-9]{64}$"
    )
    model_name: str = Field(min_length=1, max_length=256)
    model_version: str = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def _identity(self) -> Self:
        if (self.embedding_artifact_sha256 is None) == (
            self.embedding_remote_identity_sha256 is None
        ):
            raise ValueError("Ambiguous embedding identity")
        return self

    def fields(self) -> dict[str, str]:
        """Project the exact values covered by the ESKG write receipt."""
        fields = {
            "embedding_profile": self.embedding_profile,
            "embedding_execution_id": self.embedding_execution_id,
            "model_name": self.model_name,
            "model_version": self.model_version,
        }

        if self.embedding_artifact_sha256 is not None:
            fields["embedding_artifact_sha256"] = self.embedding_artifact_sha256
        elif self.embedding_remote_identity_sha256 is not None:
            fields["embedding_remote_identity_sha256"] = (
                self.embedding_remote_identity_sha256
            )
        return fields

    def check(self, vector: Sequence[float]) -> None:
        """Only native, unit-normalized query-compatible vectors are indexed."""
        if len(vector) != 1024 or not math.isclose(
            math.fsum(value * value for value in vector), 1.0, abs_tol=1e-4
        ):
            raise ValueError("Incompatible profiled embedding")


@dataclass(slots=True)
class EntityEmbedding:
    """A generic embedding record for the unified vector store."""

    embedding_id: str = field(default_factory=_generate_id)
    entity_id: str | None = None
    tenant_id: str = ""
    modality: str | EmbeddingModality = EmbeddingModality.DATA
    vector: list[float] = field(default_factory=list)
    confidence: float = 0.0
    metadata: dict[str, JsonValue] = field(default_factory=dict)
    is_unknown: bool = True
    provenance: EmbeddingProvenance | None = None


@dataclass(slots=True)
class EventRecord:
    """An Event (E) node in the ESKG."""

    event_id: str = field(default_factory=_generate_id)
    tenant_id: str = ""
    event_type: EventType = EventType.OBSERVATION
    timestamp: datetime = field(default_factory=datetime.now)
    location_coords: list[float] | None = None
    properties: dict[str, JsonValue] = field(default_factory=dict)
    ontology_ref: GolReference | None = None


@dataclass(slots=True)
class EntityStateRecord:
    """A State (S) record stored in TimescaleDB."""

    entity_id: str
    event_id: str
    state_type: str
    state_value: dict[str, JsonValue]
    event_time: datetime
    tenant_id: str


@dataclass(frozen=True, slots=True)
class GraphVertex:
    """A vertex to create/update in Apache AGE."""

    vertex_id: str
    label: str
    tenant_id: str = ""
    properties: dict[str, JsonValue] = field(default_factory=dict)
    ontology_ref: GolReference | None = None


@dataclass(frozen=True, slots=True)
class GraphEdge:
    """An edge to create in Apache AGE between two entities."""

    source_vertex_id: str
    target_vertex_id: str
    edge_type: str
    tenant_id: str = ""
    properties: dict[str, JsonValue] = field(default_factory=dict)
