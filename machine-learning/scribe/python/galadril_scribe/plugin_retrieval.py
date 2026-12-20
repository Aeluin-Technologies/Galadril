"""Resolve candidates through an isolated runtime under a live GOL transfer."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Annotated, Protocol

from galadril_ontology import (
    GolBlockContract,
    GolDenied,
    GolRequest,
    GolRuntimeManager,
    active_gol_lease,
    protected_gol_effect,
)
from galadril_ontology.effect_deadline import (
    EFFECT_WINDOW_SECONDS,
    RemoteEffect,
)
from galadril_pipeline.capabilities import CapabilityId
from pydantic import ConfigDict, Field, ValidationError

from galadril_scribe.retrieval_contracts import Contract

_MAX_CANDIDATES = 64
_MAX_REPLY_BYTES = 16 * 1024

_Alias = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")]
_BindingId = Annotated[str, Field(min_length=1, max_length=128)]


class ResourceCapability(Contract):
    """Identity resolved from the approved Registry publication and runtime."""

    capability_id: CapabilityId
    capability_version: Annotated[str, Field(min_length=1, max_length=64)]
    artifact_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class ResourceResolverBinding(Contract):
    """Host-owned projection of an exact published resource resolution block."""

    tenant_id: _BindingId
    pipeline_id: _BindingId
    revision_id: _BindingId
    block_id: _BindingId
    capability: ResourceCapability
    transfer_symbol: Annotated[str, Field(min_length=1, max_length=512)]

    def matches(self, scope: GolRequest) -> bool:
        """Preserve the immutable publication and block across the authority check."""
        return (
            self.tenant_id,
            self.pipeline_id,
            self.revision_id,
            self.block_id,
        ) == (
            scope.tenant_id,
            scope.pipeline_id,
            scope.pipeline_revision_id,
            scope.block_id,
        )


class ResourceCandidate(Contract):
    """An opaque host alias for evidence projected from the admitted source."""

    alias: _Alias
    source_object_id: Annotated[
        str, Field(min_length=1, max_length=4096, repr=False)
    ]


class ResourceLookup(Contract):
    """Query and candidates derived by the host from the calculation source."""

    query: Annotated[str, Field(min_length=1, max_length=2048, repr=False)]
    candidates: Annotated[
        tuple[ResourceCandidate, ...],
        Field(min_length=1, max_length=_MAX_CANDIDATES),
    ]


class ResourceProjection(Contract):
    """The only information released to an isolated resource workload."""

    query: Annotated[str, Field(min_length=1, max_length=2048, repr=False)]
    aliases: Annotated[
        tuple[_Alias, ...], Field(min_length=1, max_length=_MAX_CANDIDATES)
    ]


class _Selection(Contract):
    model_config = ConfigDict(strict=True)
    aliases: Annotated[tuple[_Alias, ...], Field(max_length=_MAX_CANDIDATES)]


@dataclass(frozen=True, slots=True)
class RuntimeReply:
    """A bounded reply and terminal evidence supplied by the host supervisor."""

    payload: bytes
    completed_request_ids: tuple[str, ...]


class ResourceResolutionRuntime(Protocol):
    """An operator-configured handle to an isolated execution boundary.

    Verify identity from the admitted executable rather than the plugin reply.
    Enforce the response body budget while reading and furnish terminal evidence
    only when work for the exact request has stopped. No Gateway credential or
    infrastructure lookup should be available on the plugin side of this port.
    """

    @property
    def identity(self) -> ResourceCapability:
        """Return the immutable capability identity verified by the supervisor."""
        ...

    async def resolve(
        self, payload: bytes, headers: dict[str, str]
    ) -> RuntimeReply:
        """Execute with the fixed deployment identity and effect correlation."""
        ...


class ResourceResolver:
    """Constrain extension output to the host's source-authorized candidates."""

    def __init__(
        self, gol: GolRuntimeManager, runtime: ResourceResolutionRuntime
    ) -> None:
        """Install the authorization client and host-selected runtime handle."""
        self._gol = gol
        self._runtime = runtime

    async def resolve(
        self,
        scope: GolRequest,
        binding: ResourceResolverBinding,
        lookup: ResourceLookup,
        *,
        admission: str | None,
    ) -> tuple[ResourceCandidate, ...]:
        """Return selected evidence aliases after Gateway settles the transfer.

        The host must supply a verified publication binding and the original
        source projection. Selection never authorizes a new resource read.
        A caller opening a later effect must obtain its own live authorization.
        """
        candidates = {
            candidate.alias: candidate for candidate in lookup.candidates
        }
        if (
            active_gol_lease() is not None
            or scope.metadata_target is not None
            or not binding.matches(scope)
            or self._runtime.identity != binding.capability
            or len(candidates) != len(lookup.candidates)
            or any(
                candidate.source_object_id != scope.source_object_id
                for candidate in lookup.candidates
            )
        ):
            raise GolDenied("Resource resolution scope unavailable")

        payload = ResourceProjection(
            query=lookup.query, aliases=tuple(candidates)
        )
        contract = GolBlockContract(
            required_symbol_keys=(binding.transfer_symbol,)
        )
        deadline = asyncio.get_running_loop().time() + EFFECT_WINDOW_SECONDS
        effect = RemoteEffect()
        async with (
            asyncio.timeout_at(deadline),
            self._gol.bind(scope, contract, admission=admission),
            protected_gol_effect(
                operation="transfer",
                target=binding.transfer_symbol,
                destination="llm",
                purpose="extraction",
                tenant_id=scope.tenant_id,
                remote_effect=effect,
            ),
        ):
            reply = await self._runtime.resolve(
                payload.model_dump_json().encode(),
                {
                    **effect.request_headers(deadline),
                    "x-galadril-execution-tenant": scope.tenant_id,
                },
            )
            effect.confirm(reply.completed_request_ids)
            if len(reply.payload) > _MAX_REPLY_BYTES:
                raise GolDenied("Resource selection exceeds limit")
            try:
                selected = _Selection.model_validate_json(reply.payload).aliases
            except ValidationError:
                raise GolDenied("Resource selection invalid") from None
            if len(set(selected)) != len(selected) or any(
                alias not in candidates for alias in selected
            ):
                raise GolDenied("Resource selection outside authorized scope")
            return tuple(candidates[alias] for alias in selected)
