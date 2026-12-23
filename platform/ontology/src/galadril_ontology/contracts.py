"""Authorized GOL transport projections; Rust remains the semantic authority."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from gol import (
    AuthorizedSymbol as AuthorizedSymbol,
)
from gol import (
    GolProjection,
    GolSymbolKind,
    Transport,
    normalize_tenant_id,
    validate_symbol_key,
)
from pydantic import Field, JsonValue, field_validator, model_validator


class GolLease(GolProjection):
    """The calculation handle must never enter model prompts or public payloads."""

    computation_scope: str | None = Field(
        default=None,
        alias="computationScope",
        pattern="^[0-9a-f]{64}$",
        repr=False,
        exclude=True,
    )
    context_id: str = Field(
        alias="contextId",
        min_length=1,
        max_length=256,
        repr=False,
        exclude=True,
    )

    def projection(self) -> GolProjection:
        """Removes opaque execution handles before model or API serialization."""
        return GolProjection.model_validate(self.model_dump())


class GolRequest(Transport):
    """Binds a calculation to its exact source object and published block."""

    tenant_id: str = Field(alias="tenantId")
    pipeline_id: str = Field(alias="pipelineId", min_length=1, max_length=128)
    pipeline_revision_id: str = Field(
        alias="pipelineRevisionId", min_length=1, max_length=128
    )
    block_id: str = Field(alias="blockId", min_length=1, max_length=128)
    source_object_id: str = Field(
        alias="sourceObjectId", min_length=1, max_length=4096
    )
    metadata_target: str | None = Field(
        default=None,
        alias="metadataTarget",
        min_length=1,
        max_length=512,
        exclude=True,
    )

    @field_validator("tenant_id")
    @classmethod
    def tenant(cls, value: str) -> str:
        return normalize_tenant_id(value)

    @model_validator(mode="after")
    def source_scope(self) -> GolRequest:
        if not self.source_object_id.startswith("raw:" + self.tenant_id + "/"):
            raise ValueError("GOL source object unavailable")
        return self


class GolBlockContract(Transport):
    """Deployment selectors convey requirements, never security decisions."""

    state_symbol_key: str | None = Field(default=None, max_length=512)
    derived_symbol_key: str | None = Field(default=None, max_length=512)
    required_symbol_keys: tuple[str, ...] = Field(default=(), max_length=1024)
    allowed_kinds: tuple[GolSymbolKind, ...] = ()


GolOperation = Literal["read", "write", "execute", "transfer", "describe"]


class GolHandoff(Transport):
    """Names the command selected for a permitted broker release."""

    block_id: str = Field(alias="blockId", min_length=1, max_length=128)
    command_id: UUID = Field(alias="commandId")


class GolRelatedResource(Transport):
    """Select one immutable resource bound into the admitted primary."""

    symbol: str = Field(min_length=1, max_length=512)
    index: int = Field(strict=True, ge=0, le=31)
    source_key: str = Field(
        alias="sourceKey", min_length=1, max_length=1024, repr=False
    )
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$", repr=False)


class GolEffect(Transport):
    """An effect description conveys no authority until the host retains its permit."""

    operation: GolOperation
    target: str = Field(min_length=1, max_length=512)
    destination: str = Field(min_length=1, max_length=128)
    purpose: str = Field(min_length=1, max_length=128)
    instance_id: str | None = Field(
        default=None, alias="instanceId", max_length=512
    )
    proposal: dict[str, JsonValue] | None = None
    receipt: str | None = Field(default=None, max_length=65536, repr=False)
    handoff: GolHandoff | None = None
    read_fields: tuple[str, ...] | None = Field(
        default=None, alias="readFields", min_length=1, max_length=128
    )

    related_resource: GolRelatedResource | None = Field(
        default=None, alias="relatedResource", repr=False
    )
    embedding_space_id: str | None = Field(
        default=None,
        alias="embeddingSpaceId",
        pattern=r"^[a-f0-9]{64}$",
        repr=False,
    )

    @model_validator(mode="after")
    def scoped_transfer(self) -> GolEffect:
        """This selector cannot add authority to another kind of effect."""
        if self.related_resource is None and self.embedding_space_id is None:
            return self
        if self.related_resource is not None and (
            self.embedding_space_id is not None
            or self.target != self.related_resource.symbol
        ):
            raise ValueError("Invalid related resource transfer")
        if (
            self.operation != "transfer"
            or self.destination != "llm"
            or self.purpose != "extraction"
            or self.instance_id is not None
            or self.proposal is not None
            or self.receipt is not None
            or self.handoff is not None
            or self.read_fields is not None
        ):
            raise ValueError("Invalid scoped transfer")
        return self

    @field_validator("target")
    @classmethod
    def effect_target(cls, value: str) -> str:
        return validate_symbol_key(value)
