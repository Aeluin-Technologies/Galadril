"""Canonical v1 embedding identity shared by Registry, Vision and Scribe.

A valid hash certifies the shape and content of a description. Approval
belongs to the current tenant Registry and observation to the loaded adapter.
"""

import hashlib
import json
from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Modality = Literal["audio", "image", "text", "video"]
Metric = Literal["cosine", "l2"]


def _short(value: str) -> str:
    if not value or value.strip() != value or len(value.encode()) > 256:
        raise ValueError("Invalid encoder identifier")
    return value


_Name = Annotated[str, AfterValidator(_short)]


def _digest(fields: Mapping[str, object]) -> str:
    raw = json.dumps(
        fields, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(raw.encode()).hexdigest()


class _Description(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, hide_input_in_errors=True
    )


class Encoder(_Description):
    """The exact native model, preparation and vector production contract."""

    execution_id: Digest
    model: _Name
    revision: _Name
    artifact_sha256: Digest
    modalities: tuple[Modality, ...] = Field(
        strict=False, min_length=1, max_length=4
    )
    preprocessing: _Name
    tokenizer: _Name
    pooling: _Name
    normalization: Literal["l2"]
    parameters: Mapping[_Name, _Name] = Field(max_length=64)
    instruction: str = Field(max_length=4096)

    @field_validator("parameters")
    @classmethod
    def _freeze(cls, values: Mapping[str, str]) -> Mapping[str, str]:
        if any(len(key.encode()) > 64 for key in values):
            raise ValueError("Oversized encoder parameter name")
        return MappingProxyType(dict(values))

    @field_serializer("parameters")
    def _parameters(self, values: Mapping[str, str]) -> dict[str, str]:
        return dict(values)

    @model_validator(mode="after")
    def _validate_identity(self) -> Self:
        if tuple(sorted(set(self.modalities))) != self.modalities:
            raise ValueError("Noncanonical encoder modalities")
        if len(self.instruction.encode()) > 4096:
            raise ValueError("Oversized encoder instruction")
        if (
            _digest(self.model_dump(mode="json", exclude={"execution_id"}))
            != self.execution_id
        ):
            raise ValueError("Execution identity mismatch")
        return self

    @classmethod
    def observe(
        cls,
        *,
        model: str,
        revision: str,
        artifact_sha256: str,
        modalities: tuple[Modality, ...],
        preprocessing: str,
        tokenizer: str,
        pooling: str,
        normalization: Literal["l2"],
        parameters: Mapping[str, str],
        instruction: str,
    ) -> Self:
        """Fingerprint observed settings without accepting an expected identity."""
        values: dict[str, object] = {
            "model": model,
            "revision": revision,
            "artifact_sha256": artifact_sha256,
            "modalities": modalities,
            "preprocessing": preprocessing,
            "tokenizer": tokenizer,
            "pooling": pooling,
            "normalization": normalization,
            "parameters": dict(parameters),
            "instruction": instruction,
        }
        return cls.model_validate({**values, "execution_id": _digest(values)})


class EmbeddingProfile(_Description):
    """Both roles and the distance metric define a retrieval space."""

    space_id: Digest
    version: int = Field(ge=1, le=1)
    dimension: int = Field(ge=1, le=4096)
    metric: Metric
    query: Encoder
    index: Encoder

    @model_validator(mode="after")
    def _validate_identity(self) -> Self:
        for encoder in (self.query, self.index):
            dimensions = encoder.parameters.get("dimensions")
            if dimensions is not None and dimensions != str(self.dimension):
                raise ValueError("Encoder dimensions differ from the space")
        if (
            _digest(self.model_dump(mode="json", exclude={"space_id"}))
            != self.space_id
        ):
            raise ValueError("Embedding space identity mismatch")
        return self

    @classmethod
    def create(
        cls, *, query: Encoder, index: Encoder, dimension: int, metric: Metric
    ) -> Self:
        """Derive a proposed space without conferring Registry approval."""
        values: dict[str, object] = {
            "version": 1,
            "dimension": dimension,
            "metric": metric,
            "query": query.model_dump(mode="json"),
            "index": index.model_dump(mode="json"),
        }
        return cls.model_validate({**values, "space_id": _digest(values)})
