"""Bounded GOL projections and opaque vault requests for installed plugins.

Only the host can supply an authenticated scope, authorize an effect and bind a
proposal to a concrete revision. A returned projection never conveys authority.
"""

from __future__ import annotations

from typing import Annotated, Literal, Protocol, Self

from galadril_pipeline.capabilities import CapabilityId
from galadril_pipeline.embedding_profiles import Digest
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    model_validator,
)

from galadril_plugin_sdk.frontend import FrontendIdentifier, LocalSymbol


def _non_nil(value: str) -> str:
    if value == "00000000-0000-0000-0000-000000000000":
        raise ValueError("Nil UUID")
    return value


type InstanceId = Annotated[
    str,
    Field(pattern=r"^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$"),
    AfterValidator(_non_nil),
]
type DocumentId = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
type Name = LocalSymbol
type SymbolKind = Literal["entity", "relation"]
type State = Literal["active", "retired"]


class _Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        hide_input_in_errors=True,
        revalidate_instances="always",
        allow_inf_nan=False,
    )


class VaultReference(_Contract):
    """Opaque handle pinned to a single revision. Never contains the value."""

    reference: str = Field(
        pattern=r"^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$",
        repr=False,
    )
    revision: int = Field(ge=1, le=2**63 - 1)


class VaultIntent(_Contract):
    """Request one host-side effect. The plugin cannot select a destination."""

    resource_id: InstanceId = Field(repr=False)
    slot: FrontendIdentifier
    secret: VaultReference = Field(repr=False)
    purpose: Literal[
        "service_use", "document_inject", "export", "transmit", "model"
    ]


class VaultPseudonym(VaultReference):
    """Protected, deterministic HMAC for an exact secret revision."""

    pseudonym: str = Field(
        pattern=r"^[a-zA-Z0-9_-]{42}[AEIMQUYcgkosw048]$", repr=False
    )


class VaultEffects(Protocol):
    """Authorized service use within a single installation and workspace."""

    async def pseudonymize(
        self, intent: VaultIntent, identifier: str
    ) -> VaultPseudonym:
        """Return a pseudonym only. No operation returns key bytes."""
        ...


class DefinitionPin(_Contract):
    """One exact symbol in an immutable GOLC generation."""

    ontology_id: CapabilityId
    module_version: str = Field(min_length=1, max_length=256)
    source_revision: str = Field(pattern=r"^[A-Za-z0-9_-]{1,256}$")
    generation: str = Field(pattern=r"^[0-9a-f]{32}$")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    symbol: Name
    kind: SymbolKind


class Assertion(_Contract):
    """An attributed field assertion with an attached Library document."""

    field: Name
    document: DocumentId = Field(repr=False)


class InstanceBody(_Contract):
    """Full replacement. GOL integers are decimal strings on the wire."""

    fields: dict[Name, JsonValue] = Field(
        default_factory=dict, max_length=64, repr=False
    )
    roles: dict[Name, tuple[InstanceId, ...]] = Field(
        default_factory=dict, max_length=32, repr=False
    )
    documents: tuple[DocumentId, ...] = Field(
        default=(), max_length=32, repr=False
    )
    assertions: tuple[Assertion, ...] = Field(
        default=(), max_length=64, repr=False
    )

    @model_validator(mode="after")
    def bounded(self) -> Self:
        """Reject dangling evidence and over-budget submissions locally."""
        if (
            len(set(self.documents)) != len(self.documents)
            or sum(map(len, self.roles.values())) > 128
            or any(len(set(ids)) != len(ids) for ids in self.roles.values())
            or len(set(self.assertions)) != len(self.assertions)
            or any(
                a.field not in self.fields or a.document not in self.documents
                for a in self.assertions
            )
            or len(self.model_dump_json().encode()) > 65536
        ):
            raise ValueError("Invalid instance body")
        return self


class InstanceProposal(_Contract):
    """Untrusted result of a pipeline step. It cannot pick a write target."""

    symbol: Name
    body: InstanceBody


class InstanceCommit(_Contract):
    """Host-reviewed write. Retries reuse both IDs and the entire request."""

    request_id: InstanceId
    instance_id: InstanceId
    expected_revision: int = Field(ge=0, lt=2**63 - 1)
    definition: DefinitionPin
    body: InstanceBody
    state: State = "active"
    migrate_from: DefinitionPin | None = None


class Instance(_Contract):
    """An authoritative revision returned by Gateway after access checks."""

    tenant_id: str = Field(min_length=1, max_length=256, repr=False)
    actor_id: str = Field(min_length=1, max_length=256, repr=False)
    workspace_id: InstanceId
    installation_id: InstanceId
    instance_id: InstanceId
    revision: int = Field(ge=1, le=2**63 - 1)
    definition: DefinitionPin
    state: State
    body: InstanceBody


class InstanceSearch(_Contract):
    """Exact field predicates and direct links within a single release."""

    symbol: Name
    fields: dict[Name, JsonValue] = Field(
        default_factory=dict, max_length=64, repr=False
    )
    related_to: InstanceId | None = None
    document_id: DocumentId | None = Field(default=None, repr=False)
    after: InstanceId | None = None
    limit: int = Field(default=1, ge=1, le=64)


class InstanceGraphSearch(_Contract):
    """Rank the model-authorized neighborhood in explicitly selected spaces."""

    instance_id: InstanceId = Field(repr=False)
    query: str = Field(min_length=1, max_length=2048, repr=False)
    space_ids: tuple[Digest, ...] = Field(min_length=1, max_length=2)
    limit: int = Field(default=1, ge=1, le=64)

    @model_validator(mode="after")
    def bounded(self) -> Self:
        """One vote per space and a bounded UTF-8 question."""
        if (
            not self.query.strip()
            or len(self.query.encode()) > 2048
            or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in self.query)
            or len(set(self.space_ids)) != len(self.space_ids)
        ):
            raise ValueError("Invalid graph search")
        return self


class InstanceHit(_Contract):
    """An associative suggestion about a pinned revision, with no read grant."""

    instance_id: InstanceId = Field(repr=False)
    revision: int = Field(ge=1, le=2**63 - 1)
    rank: int = Field(ge=1, le=64)
    source: Literal["gol_association"] = "gol_association"


class InstanceContext(_Contract):
    """A bounded read result. Refresh authorization on every use."""

    version: int = Field(ge=1, le=1)
    instances: tuple[Instance, ...] = Field(
        min_length=1, max_length=64, repr=False
    )

    @model_validator(mode="after")
    def one_scope(self) -> Self:
        """Reject duplicate nodes and cross-scope joins before traversal."""
        scopes = {
            (
                row.tenant_id,
                row.actor_id,
                row.workspace_id,
                row.installation_id,
                row.definition.ontology_id,
                row.definition.module_version,
                row.definition.source_revision,
                row.definition.generation,
                row.definition.sha256,
            )
            for row in self.instances
        }
        if len(scopes) != 1 or len(
            {row.instance_id for row in self.instances}
        ) != len(self.instances):
            raise ValueError("Inconsistent instance context")
        return self


class ModelContext(InstanceContext):
    """Projection from the dedicated model-authorized operation only."""


class Property(_Contract):
    """Published field metadata."""

    key: str
    name: Name
    type_name: str


class Role(_Contract):
    """Published relationship cardinality."""

    name: Name
    target: str
    minimum: int = Field(ge=0)
    maximum: int | None = Field(default=None, ge=0)


class InstanceSchema(_Contract):
    """Authorized schema projection for a generic editor."""

    key: str
    name: Name
    kind: SymbolKind
    references: tuple[str, ...]
    properties: tuple[Property, ...]
    roles: tuple[Role, ...]


class InstanceDescription(_Contract):
    """Authorized schema and exact generation for the next command."""

    definition: DefinitionPin
    projection: InstanceSchema = Field(alias="schema")


class InstanceReader(Protocol):
    """Read port for consumers that may only access model projections."""

    async def model_context(self, instance_id: str) -> ModelContext:
        """Request a fresh model-authorized context for this root."""
        ...


class InstanceStore(Protocol):
    """Host port for authenticated applications. Isolated workers only propose."""

    async def describe(self, symbol: str) -> InstanceDescription: ...
    async def get(self, instance_id: str) -> Instance: ...
    async def search(self, query: InstanceSearch) -> tuple[Instance, ...]: ...
    async def graph_search(
        self, query: InstanceGraphSearch
    ) -> tuple[InstanceHit, ...]: ...
    async def context(self, instance_id: str) -> InstanceContext: ...
    async def commit(self, command: InstanceCommit) -> Instance: ...
