"""Small typed asynchronous client for Registry runtime reads."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, cast
from urllib.parse import urlsplit

import grpc
from google.protobuf.message import Message
from pydantic import BaseModel, ConfigDict, field_validator

from . import registry_pb2


class RegistryConfig(BaseModel):
    """Internal Registry endpoint for tenant and artifact reads."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    endpoint: str = "http://registry:50052"

    @field_validator("endpoint")
    @classmethod
    def validate_endpoint(cls, value: str) -> str:
        """Rejects credentials and storage-like paths at the client boundary."""
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or parsed.hostname is None
            or parsed.port is None
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Registry endpoint must be an HTTP authority")
        return value.rstrip("/")

    @property
    def target(self) -> str:
        """Returns the host and port expected by grpcio."""
        parsed = urlsplit(self.endpoint)
        return parsed.netloc

    @property
    def uses_tls(self) -> bool:
        """Reports whether the configured authority requires verified TLS."""
        return urlsplit(self.endpoint).scheme == "https"


@dataclass(frozen=True, slots=True)
class PipelineArtifact:
    """Published pipeline pinned to an immutable Registry revision."""

    pipeline_id: str
    revision_id: str
    definition_json: bytes


@dataclass(frozen=True, slots=True)
class GolBindingArtifact:
    """Immutable backend mapping; it does not authorize ontology disclosure."""

    pipeline_id: str
    block_id: str
    ontology_id: str
    generation: str
    source_revision: str
    symbols: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TenantArtifact:
    """Initialized tenant with its current opaque Registry revision."""

    tenant_id: str
    head_revision_id: str


@dataclass(frozen=True, slots=True)
class TenantValidation:
    """Physical S3 existence result for one caller-supplied tenant."""

    tenant_id: str
    exists: bool


class _PipelineMessage(Protocol):
    pipeline_id: str
    head_revision_id: str
    definition_json: bytes


class _PipelineListMessage(Protocol):
    pipelines: Sequence[_PipelineMessage]


class _GolBindingMessage(Protocol):
    pipeline_id: str
    block_id: str
    ontology_id: str
    generation: str
    source_revision: str
    symbols: Sequence[str]


class _TenantMessage(Protocol):
    tenant_id: str
    head_revision_id: str


class _TenantValidationMessage(Protocol):
    tenant_id: str
    exists: bool


class _TenantValidationListMessage(Protocol):
    tenants: Sequence[_TenantValidationMessage]


class _TenantPageMessage(Protocol):
    tenant_ids: Sequence[str]
    next_page_token: str


def _serialize(message: object) -> bytes:
    """Serializes generated protobufs without leaking dynamic types outward."""
    return cast(Message, message).SerializeToString()


def _pipeline_list(data: bytes) -> object:
    """Decodes a generated list response behind a typed wrapper."""
    return registry_pb2.ListPipelinesResponse.FromString(data)


def _pipeline(data: bytes) -> object:
    """Decodes a generated pipeline response behind a typed wrapper."""
    return registry_pb2.Pipeline.FromString(data)


def _gol_binding(data: bytes) -> object:
    """Decodes a generated ontology response behind a typed wrapper."""
    return registry_pb2.GolBinding.FromString(data)


def _tenant(data: bytes) -> object:
    """Decodes a generated tenant response behind a typed wrapper."""
    return registry_pb2.Tenant.FromString(data)


def _tenant_validations(data: bytes) -> object:
    """Decodes bounded tenant validation results."""
    return registry_pb2.ValidateTenantsResponse.FromString(data)


def _tenant_page(data: bytes) -> object:
    """Keeps storage pagination opaque to runtime callers."""
    return registry_pb2.ListTenantsResponse.FromString(data)


def _delete_tenant(data: bytes) -> object:
    """Decodes the empty GDPR purge acknowledgement."""
    return registry_pb2.DeleteTenantResponse.FromString(data)


def _validated_tenant(value: str) -> str:
    """Rejects tenant identifiers that could escape server-side resolution."""
    if (
        not 1 <= len(value) <= 64
        or not value.isascii()
        or not all(
            character.isalnum() or character in "_-" for character in value
        )
    ):
        raise ValueError("Registry tenant contains unsupported characters")
    return value


class RegistryClient:
    """Owns one grpcio channel and exposes only typed Registry operations."""

    __slots__ = ("_channel", "_uses_tls")

    def __init__(self, config: RegistryConfig) -> None:
        self._uses_tls = config.uses_tls
        if self._uses_tls:
            self._channel = grpc.aio.secure_channel(
                config.target, grpc.ssl_channel_credentials()
            )
        else:
            self._channel = grpc.aio.insecure_channel(config.target)

    async def close(self) -> None:
        """Closes the underlying HTTP/2 channel."""
        await self._channel.close()

    async def list_tenants(self) -> tuple[str, ...]:
        """Discovers initialized tenants from the trusted Registry namespace."""
        tenants: dict[str, None] = {}
        seen: set[str] = set()
        token: str | None = None
        while True:
            response = cast(
                _TenantPageMessage,
                await self._channel.unary_unary(
                    "/galadril.registry.v1.Registry/ListTenants",
                    request_serializer=_serialize,
                    response_deserializer=_tenant_page,
                )(
                    registry_pb2.ListTenantsRequest(
                        limit=100, page_token=token
                    ),
                    timeout=30,
                ),
            )
            if len(response.tenant_ids) > 100:
                raise ValueError("Registry tenant discovery page exceeds limit")
            for tenant in response.tenant_ids:
                tenants[_validated_tenant(tenant)] = None
            token = response.next_page_token
            if not token:
                return tuple(tenants)
            if len(token) > 4096 or token in seen:
                raise ValueError("Registry tenant discovery cursor is invalid")
            seen.add(token)

    async def validate_tenants(
        self, tenant_ids: Sequence[str]
    ) -> tuple[TenantValidation, ...]:
        """Checks only the explicitly supplied tenant identities."""
        if not 1 <= len(tenant_ids) <= 100:
            raise ValueError("Tenant validation accepts 1 to 100 entries")
        values = tuple(_validated_tenant(value) for value in tenant_ids)
        response = cast(
            _TenantValidationListMessage,
            await self._channel.unary_unary(
                "/galadril.registry.v1.Registry/ValidateTenants",
                request_serializer=_serialize,
                response_deserializer=_tenant_validations,
            )(registry_pb2.ValidateTenantsRequest(tenant_ids=values)),
        )
        return tuple(
            TenantValidation(tenant_id=item.tenant_id, exists=item.exists)
            for item in response.tenants
        )

    async def get_tenant(self, tenant_id: str) -> TenantArtifact:
        """Reads one initialized tenant without creating storage."""
        item = cast(
            _TenantMessage,
            await self._channel.unary_unary(
                "/galadril.registry.v1.Registry/GetTenant",
                request_serializer=_serialize,
                response_deserializer=_tenant,
            )(
                registry_pb2.GetTenantRequest(
                    tenant_id=_validated_tenant(tenant_id)
                )
            ),
        )
        return TenantArtifact(item.tenant_id, item.head_revision_id)

    async def put_tenant(self, tenant_id: str) -> TenantArtifact:
        """Idempotently initializes one tenant's Registry storage."""
        item = cast(
            _TenantMessage,
            await self._channel.unary_unary(
                "/galadril.registry.v1.Registry/PutTenant",
                request_serializer=_serialize,
                response_deserializer=_tenant,
            )(
                registry_pb2.PutTenantRequest(
                    tenant_id=_validated_tenant(tenant_id)
                )
            ),
        )
        return TenantArtifact(item.tenant_id, item.head_revision_id)

    async def delete_tenant(
        self,
        tenant_id: str,
        *,
        confirmation_tenant_id: str,
        gateway_key: bytes | None = None,
    ) -> None:
        """Purge one tenant after an exact GDPR confirmation.

        Registry requires a Gateway credential. Supply the 32-byte key
        only over TLS or use a channel authenticated by the Gateway.
        """
        tenant = _validated_tenant(tenant_id)
        confirmation = _validated_tenant(confirmation_tenant_id)
        if tenant != confirmation:
            raise ValueError("Tenant purge confirmation mismatch")
        metadata: tuple[tuple[str, str], ...] = ()
        if gateway_key is not None:
            if not self._uses_tls or len(gateway_key) != 32:
                raise ValueError(
                    "Gateway authentication requires TLS and a 32-byte key"
                )
            metadata = (("x-galadril-registry-key", gateway_key.hex()),)
        await self._channel.unary_unary(
            "/galadril.registry.v1.Registry/DeleteTenant",
            request_serializer=_serialize,
            response_deserializer=_delete_tenant,
        )(
            registry_pb2.DeleteTenantRequest(
                tenant_id=tenant, confirmation_tenant_id=confirmation
            ),
            metadata=metadata,
        )

    async def list_published_pipelines(
        self, tenant_id: str, *, limit: int = 100
    ) -> tuple[PipelineArtifact, ...]:
        """Lists deployed definitions pinned to their compiled snapshots.

        Registry puts the snapshot revision in ``head_revision_id``. The
        publication pointer stored inside that snapshot is historical.
        """
        response = cast(
            _PipelineListMessage,
            await self._channel.unary_unary(
                "/galadril.registry.v1.Registry/ListPublishedPipelines",
                request_serializer=_serialize,
                response_deserializer=_pipeline_list,
            )(
                registry_pb2.ListPublishedPipelinesRequest(
                    tenant_id=_validated_tenant(tenant_id), limit=limit
                )
            ),
        )
        artifacts: list[PipelineArtifact] = []
        for item in response.pipelines:
            revision_id = item.head_revision_id
            if not revision_id:
                raise ValueError("Registry runtime revision is missing")
            artifacts.append(
                PipelineArtifact(
                    pipeline_id=item.pipeline_id,
                    revision_id=revision_id,
                    definition_json=item.definition_json,
                )
            )
        return tuple(artifacts)

    async def get_runtime_pipeline(
        self, tenant_id: str, pipeline_id: str, revision_id: str
    ) -> PipelineArtifact:
        """Loads the deployed snapshot and verifies its compiled revision."""
        item = cast(
            _PipelineMessage,
            await self._channel.unary_unary(
                "/galadril.registry.v1.Registry/GetRuntimePipeline",
                request_serializer=_serialize,
                response_deserializer=_pipeline,
            )(
                registry_pb2.GetRuntimePipelineRequest(
                    tenant_id=_validated_tenant(tenant_id),
                    pipeline_id=pipeline_id,
                    revision_id=revision_id,
                )
            ),
        )
        if (
            item.pipeline_id != pipeline_id
            or item.head_revision_id != revision_id
        ):
            raise ValueError("Registry returned a different runtime revision")
        return PipelineArtifact(
            pipeline_id=item.pipeline_id,
            revision_id=revision_id,
            definition_json=item.definition_json,
        )

    async def get_gol_binding(
        self,
        tenant_id: str,
        pipeline_id: str,
        pipeline_revision_id: str,
        block_id: str,
    ) -> GolBindingArtifact:
        """Loads server-owned pins; Gateway admits every metadata disclosure."""
        item = cast(
            _GolBindingMessage,
            await self._channel.unary_unary(
                "/galadril.registry.v1.Registry/GetGolBinding",
                request_serializer=_serialize,
                response_deserializer=_gol_binding,
            )(
                registry_pb2.GetGolBindingRequest(
                    tenant_id=_validated_tenant(tenant_id),
                    pipeline_id=pipeline_id,
                    pipeline_revision_id=pipeline_revision_id,
                    block_id=block_id,
                )
            ),
        )
        return GolBindingArtifact(
            pipeline_id=item.pipeline_id,
            block_id=item.block_id,
            ontology_id=item.ontology_id,
            generation=item.generation,
            source_revision=item.source_revision,
            symbols=tuple(item.symbols),
        )
