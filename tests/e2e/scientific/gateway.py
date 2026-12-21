"""Authorized source lifecycle through the same Gateway fields as Studio."""

import asyncio
import re
from collections.abc import Awaitable, Callable, Mapping
from typing import Annotated, Literal, Protocol, TypedDict

from pydantic import BaseModel, ConfigDict, Field


class Gateway(Protocol):
    """Structural subset of tests/e2e/clients.GatewayClient."""

    async def execute(
        self,
        token: str,
        query: str,
        variables: Mapping[str, object] | None = None,
    ) -> dict[str, object]:
        """Run an authenticated operation and reject all field errors."""
        ...


class Claims(Protocol):
    """Issued session scope, independently verified by the Gateway."""

    @property
    def tenant_id(self) -> str:
        """Return the requested tenant."""
        ...

    @property
    def sub(self) -> str:
        """Return the authenticated user."""
        ...


class _Record(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, hide_input_in_errors=True
    )


type Slug = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,62}$")]
type Name = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,126}$")]


class Deployment(_Record):
    """Approved logical bindings only. One independent worker per tenant."""

    tenant: Slug
    worker: Slug
    user: Name
    connection: Slug
    selection: Slug
    connector: Slug
    group: Slug
    pipeline: Name
    revision: str = Field(pattern=r"^[0-9a-zA-Z_-]{20,128}$")
    source: Name
    ontology: Name
    symbol: Name
    catalog: Name
    interval: int = Field(default=30, ge=1, le=86400)
    minimum_interval: int = Field(default=30, ge=1, le=86400)
    max_bytes: int = Field(default=1048576, ge=1, le=8388608)
    file_name: Name = "samples.csv"
    purpose: Slug = "benchmark"
    classification: Literal["restricted", "internal", "public"] = "restricted"
    days: int = Field(default=1, ge=1, le=3650)

    def grant(self) -> dict[str, object]:
        """Produce one proposed operator grant for independent approval."""
        if self.interval < self.minimum_interval:
            raise ValueError("Interval below approved minimum")
        return dict(
            tenant=self.tenant,
            id=self.connection,
            connector=self.connector,
            worker=self.worker,
            classification=self.classification,
            group=self.group,
            selections=[self.selection],
            purpose=self.purpose,
            retention_days=self.days,
            min_interval_seconds=self.minimum_interval,
            max_bytes=self.max_bytes,
        )

    def spec(self) -> dict[str, object]:
        """Build the exact GraphQL pin, leaving authorization to Gateway."""
        return dict(
            connector=self.connector,
            catalogVersion=self.catalog,
            connection=self.connection,
            selection=self.selection,
            intervalSeconds=self.interval,
            group=self.group,
            pipelineId=self.pipeline,
            revisionId=self.revision,
            sourceId=self.source,
            ontologyId=self.ontology,
            symbolKey=f"{self.ontology}::{self.symbol}",
            fileName=self.file_name,
            mediaType="text/csv",
            classification=self.classification,
            purpose=self.purpose,
            retentionDays=self.days,
        )


class Policy(TypedDict):
    """Restricted template for a dedicated scientific test deployment."""

    version: int
    connections: list[dict[str, object]]
    plugins: list[dict[str, object]]


def policy(left: Deployment, right: Deployment) -> Policy:
    """Reject worker or tenant reuse before rendering the aggregate policy."""
    if left.tenant == right.tenant or left.worker == right.worker:
        raise ValueError("Expected distinct tenants and workers")
    return Policy(
        version=1, connections=[left.grant(), right.grant()], plugins=[]
    )


_FIELDS = """{
  revision
  items {
    id version state status
    spec {
      connector catalogVersion connection selection intervalSeconds group
      pipelineId revisionId sourceId ontologyId symbolKey fileName mediaType
      classification purpose retentionDays
    }
  }
}"""
_QUERY = "query { acquisitionSources " + _FIELDS + " }"
_PUBLICATION = """
query Published($id:String!) {
  pipelineDefinition(pipelineId:$id) { pipelineId publishedRevisionId lifecycle }
  ontologyBindings(pipelineId:$id,limit:100) { pipelineId ontologyId blockId }
}
"""
_CHANGE = (
    """
mutation Change($id:String!, $action:String!, $expectedRevision:String!,
                $spec:AcquisitionSpecInput) {
  changeAcquisitionSource(id:$id,action:$action,expectedRevision:$expectedRevision,spec:$spec)
"""
    + _FIELDS
    + "}"
)


class _Source(_Record):
    id: str
    version: str = Field(pattern=r"^[1-9][0-9]*$")
    state: str
    status: str
    spec: dict[str, object] | None


class _View(_Record):
    revision: str
    items: list[_Source]


class _Pipeline(_Record):
    pipeline_id: str = Field(alias="pipelineId")
    revision: str | None = Field(alias="publishedRevisionId")
    lifecycle: str


class _Ontology(_Record):
    pipeline_id: str = Field(alias="pipelineId")
    ontology_id: str = Field(alias="ontologyId")
    block: str = Field(alias="blockId")


class _Publication(_Record):
    pipeline: _Pipeline | None = Field(alias="pipelineDefinition")
    bindings: list[_Ontology] = Field(alias="ontologyBindings")


def verify_publication(
    data: Mapping[str, object], pipeline: str, revision: str, ontology: str
) -> None:
    """Require the deployed revision and all four distinct scientific bindings."""
    view = _Publication.model_validate(data)
    if (
        view.pipeline is None
        or view.pipeline.pipeline_id != pipeline
        or view.pipeline.revision != revision
        or view.pipeline.lifecycle != "deployed"
        or len(view.bindings) != 4
        or {item.block for item in view.bindings}
        != {"infer", "resolve", "sink", "discover"}
        or any(
            item.pipeline_id != pipeline or item.ontology_id != ontology
            for item in view.bindings
        )
    ):
        raise PermissionError("Unavailable published scientific binding")


class Controller:
    """Manage a fresh disposable source without retrying unknown writes."""

    def __init__(
        self,
        deployment: Deployment,
        gateway: Gateway,
        login: Callable[[str, str], Awaitable[str]],
        claims: Callable[[str], Claims],
    ) -> None:
        self.deployment = deployment
        self._gateway = gateway
        self._login = login
        self._claims = claims
        self._name = ""
        self._head = ""
        self._generation = 0
        self._state = ""

    @property
    def name(self) -> str:
        """Return the shared local identifier allocated for this run."""
        return self._name

    @property
    def generation(self) -> int:
        """Return the last generation independently observed from Gateway."""
        return self._generation

    async def _session(self) -> str:
        pin = self.deployment
        token = await self._login(pin.user, pin.tenant)
        claims = self._claims(token)
        if claims.tenant_id != pin.tenant or claims.sub != pin.user:
            raise PermissionError("Mismatched scientific session")
        return token

    async def _publication(self) -> None:
        pin = self.deployment
        data = await self._gateway.execute(
            await self._session(), _PUBLICATION, {"id": pin.pipeline}
        )
        verify_publication(data, pin.pipeline, pin.revision, pin.ontology)

    async def _read(self, action: str = "") -> _View:
        pin = self.deployment
        token = await self._session()
        if action:
            data = await self._gateway.execute(
                token,
                _CHANGE,
                {
                    "id": self._name,
                    "action": action,
                    "expectedRevision": self._head,
                    "spec": pin.spec() if action == "create" else None,
                },
            )
            return _View.model_validate(data["changeAcquisitionSource"])
        data = await self._gateway.execute(token, _QUERY)
        return _View.model_validate(data["acquisitionSources"])

    async def _transition(self, action: str, state: str) -> _Source:
        result = await self._read(action)
        (source,) = (s for s in result.items if s.id == self._name)
        changed = action not in ("", "test")
        if (
            source.state != state
            or int(source.version) != self._generation + int(changed)
            or (result.revision != self._head) != changed
        ):
            raise ValueError("Stale source revision or generation")
        self._head = result.revision
        self._generation = int(source.version)
        self._state = source.state
        if (
            action not in ("revoke", "suspend")
            and source.spec != self.deployment.spec()
        ):
            raise PermissionError("Publication no longer available")
        return source

    async def prepare(self, run: str) -> None:
        """Create and validate a dedicated source. Never adopt another run."""
        if self._name:
            raise RuntimeError("Prior source not retired")
        if not re.fullmatch("[0-9a-f]{32}", run):
            raise ValueError("Invalid trial identity")
        await self._publication()
        view = await self._read()
        name = f"science_{run}"
        if any(s.id == name for s in view.items):
            raise ValueError("Occupied source identity")
        self._name = name
        self._head = view.revision
        self._generation = 0
        self._state = ""
        await self._transition("create", "draft")
        await self._transition("validate", "validated")
        source = await self._transition("test", "validated")
        async with asyncio.timeout(90):
            while source.status == "testing":
                await asyncio.sleep(2)
                source = await self._transition("", "validated")
        if source.status != "ready":
            raise ValueError("Acquisition probe not ready")

    async def activate(self) -> int:
        """Issue one activation and return its generation fence."""
        source = await self._transition("activate", "active")
        return int(source.version)

    async def require_active(self) -> None:
        """Stop waiting on source failure without claiming successful delivery."""
        source = await self._transition("", "active")
        if source.status in {"error", "unavailable"}:
            raise AssertionError(
                f"Scientific acquisition status: {source.status}"
            )

    async def suspend(self) -> None:
        """Fence the source before withdrawing or replacing its snapshot."""
        await self._transition("suspend", "suspended")

    async def refresh_active(self) -> None:
        """Recheck the active generation after another tenant-local commit."""
        if self._state != "active":
            raise ValueError("Source is not active")
        await self._refresh()

    async def retire(self) -> None:
        """Retire only our verified source, including an unused peer probe."""
        if self._generation:
            await self._refresh()
        await self.close()

    async def _refresh(self) -> None:
        view = await self._read()
        (source,) = (item for item in view.items if item.id == self._name)
        if (
            not view.revision
            or source.state != self._state
            or int(source.version) != self._generation
            or source.spec != self.deployment.spec()
        ):
            raise ValueError("Source changed during review")
        await self._publication()
        self._head = view.revision

    async def close(self) -> None:
        """Retire only our known generation, preserving conflict detection."""
        if self._generation:
            await self._transition("revoke", "revoked")
            result = await self._read("delete")
            if result.revision == self._head or any(
                s.id == self._name for s in result.items
            ):
                raise ValueError("Source retirement not confirmed")
        self._name = ""
        self._generation = 0
        self._state = ""
