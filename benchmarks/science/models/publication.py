"""One reviewed publication through a tenant-authenticated Gateway client."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Protocol

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from science.models import Bundle, OperationalWindow, author


class Session(Protocol):
    """Client bound to verified claims and rejecting every GraphQL error."""

    @property
    def tenant(self) -> str:
        """Authenticated tenant from the session."""
        ...

    async def execute(
        self, query: str, variables: dict[str, object]
    ) -> dict[str, object]:
        """Run one operation, returning its data object."""
        ...


@dataclass(frozen=True, slots=True)
class Review:
    """Immutable transition submitted to an independent reviewer."""

    tenant: str
    draft: Bundle
    action: str
    revision: str | None


@dataclass(frozen=True, slots=True)
class Deployment:
    """Hold source, active archive, deployed revision and authoring CAS apart."""

    tenant: str
    ontology_id: str
    source_revision: str
    generation: str
    revision: str
    head: str


type Reviewer = Callable[[Review], Awaitable[bool]]
type Revision = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{20,128}$")]
_REVISION = TypeAdapter(Revision)


class _Record(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", hide_input_in_errors=True
    )


class _Summary(_Record):
    source: Revision = Field(alias="sourceRevision")


class _Save(_Record):
    summary: _Summary


class _Validation(_Record):
    status: str


class _Receipt(_Summary):
    generation: str = Field(min_length=1, max_length=256)


class _Head(_Record):
    pipeline: str = Field(alias="pipelineId")
    head: Revision = Field(alias="headRevisionId")


class _Transition(_Head):
    lifecycle: str
    published: Revision | None = Field(alias="publishedRevisionId")


_SAVE = """mutation Save($id:String!, $files:[GolSourceFileInput!]!) {
 saveGolOntology(ontologyId:$id,displayName:$id,files:$files,expectedRevision:null) {
   summary { sourceRevision }
 }
}"""
_VALIDATE = """mutation Validate($id:String!, $revision:String!) {
 validateGolOntology(ontologyId:$id,sourceRevision:$revision) { status }
}"""
_ACTIVATE = """mutation Activate($id:String!, $revision:String!) {
 publishGolOntology(ontologyId:$id,sourceRevision:$revision,expectedGeneration:null) {
   sourceRevision generation
 }
}"""
_CREATE = """mutation Create($id:String!, $draft:JSON!) {
 createPipeline(pipelineId:$id,name:$id,definition:$draft,message:"Scientific draft") {
   pipelineId headRevisionId
 }
}"""
_BIND = """mutation Bind($id:String!, $head:String!, $owner:String!, $block:String!) {
 bindGolOntology(ontologyId:$owner,pipelineId:$id,blockId:$block,expectedPipelineRevision:$head)
}"""
_AUTHOR = """mutation Author($id:String!, $head:String!, $draft:JSON!, $command:JSON!) {
 authorPipeline(pipelineId:$id,name:$id,definition:$draft,command:$command,
   expectedHeadRevisionId:$head,message:"Scientific workflow") {
   pipelineId headRevisionId lifecycle publishedRevisionId
 }
}"""


async def _gate(session: Session, review: Reviewer, request: Review) -> None:
    if (
        session.tenant != request.tenant
        or await review(request) is not True
        or session.tenant != request.tenant
    ):
        raise PermissionError("Publication review or tenant check failed")


async def _activate(
    session: Session, tenant: str, draft: Bundle, review: Reviewer
) -> _Receipt:
    await _gate(session, review, Review(tenant, draft, "save", None))
    saved = await session.execute(
        _SAVE,
        {
            "id": draft.ontology_id,
            "files": [{"path": "main.gol", "text": draft.source}],
        },
    )
    source = _Save.model_validate(saved["saveGolOntology"]).summary.source
    pin: dict[str, object] = {"id": draft.ontology_id, "revision": source}
    checked = await session.execute(_VALIDATE, pin)
    if (
        _Validation.model_validate(checked["validateGolOntology"]).status
        != "valid"
    ):
        raise ValueError("GOL compilation unavailable or invalid")
    await _gate(session, review, Review(tenant, draft, "activate", source))
    active = await session.execute(_ACTIVATE, pin)
    receipt = _Receipt.model_validate(active["publishGolOntology"])
    if receipt.source != source:
        raise ValueError("Unexpected active GOL source")
    return receipt


async def _bind(
    session: Session, tenant: str, draft: Bundle, review: Reviewer
) -> str:
    await _gate(session, review, Review(tenant, draft, "create", None))
    result = await session.execute(
        _CREATE, {"id": "observations", "draft": draft.definition}
    )
    created = _Head.model_validate(result["createPipeline"])
    if created.pipeline != "observations":
        raise ValueError("Unexpected pipeline")
    head = created.head
    for block in draft.blocks:
        await _gate(
            session, review, Review(tenant, draft, "bind." + block, head)
        )
        data = await session.execute(
            _BIND,
            {
                "id": created.pipeline,
                "owner": draft.ontology_id,
                "head": head,
                "block": block,
            },
        )
        head = _REVISION.validate_python(data["bindGolOntology"], strict=True)
    return head


async def deploy(
    session: Session,
    *,
    dataset: str,
    tenant: str,
    review: Reviewer,
    operational: OperationalWindow | None = None,
) -> Deployment:
    """Create one disposable deployment, stopping on conflicts or uncertain writes.

    A caller must reconcile prior writes through the public Gateway before
    retrying. Each mutation requires approval and its own live authorization.
    """
    model = {"causrca": "science_machine", "rivers": "science_river"}[dataset]
    draft = author(
        dataset,
        tenant,
        model=model,
        artifact_path="/models/v1",
        operational=operational,
    )
    receipt = await _activate(session, tenant, draft, review)
    head = await _bind(session, tenant, draft, review)
    prior_heads = {head}
    approved: str | None = None
    for operation, stage in (
        ("approve", "approved"),
        ("publish", "published"),
        ("deploy", "deployed"),
    ):
        await _gate(session, review, Review(tenant, draft, operation, head))
        data = await session.execute(
            _AUTHOR,
            {
                "id": "observations",
                "head": head,
                "draft": draft.definition,
                "command": json.dumps({"operation": operation}),
            },
        )
        result = _Transition.model_validate(data["authorPipeline"])
        # Registry publishes the incoming CAS head. Deployment alone exposes it.
        if (
            result.pipeline != "observations"
            or result.head in prior_heads
            or result.lifecycle != stage
            or result.published != (approved if operation == "deploy" else None)
        ):
            raise ValueError(f"Unexpected {operation} receipt")
        head = result.head
        prior_heads.add(head)
        if operation == "approve":
            approved = head
    if approved is None:
        raise ValueError("No immutable deployment receipt")
    return Deployment(
        tenant,
        draft.ontology_id,
        receipt.source,
        receipt.generation,
        approved,
        head,
    )
