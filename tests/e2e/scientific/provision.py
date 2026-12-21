"""Publish reviewed scientific fixtures in a fresh authenticated E2E stack."""

from dataclasses import dataclass, field
from hashlib import sha256

from assertions import eventually, require_mapping, require_sequence
from authentication import authenticated_token, token_claims
from clients import TENANT_ID, UPLOADER_ID, GatewayClient, RelationshipSpec
from gateway_scenario import GatewayScenario
from science.models import OperationalWindow
from science.models.publication import Review, deploy

from scientific.gateway import verify_publication

_OTHER = "isolated_e2e_tenant"
_PIPELINE = "observations"
_APPROVED = {
    OperationalWindow.QUARTER_HOUR: {
        "debug_tenant": "cad6bc087fe763d8c8e5e700077cd4aa59b5623e54020694adb7c0d0bb5c5102",
        _OTHER: "fa725b0c3ee2a6eea29e942fdda5a222ceae390715ea6e1deb4f3cdc4c001357",
    },
    OperationalWindow.HOUR: {
        "debug_tenant": "f8b4a98293de07dc56179aa3be609c5b50940ffa273e9ae3bb7111b8ecd7bed1",
        _OTHER: "4b7eeef88d47d0b50af2ebfa119c1e8c69f76b948c18b77c50f1e2159a07c604",
    },
}
_CHAIN = (
    "save",
    "activate",
    "create",
    "bind.infer",
    "bind.resolve",
    "bind.sink",
    "bind.discover",
    "approve",
    "publish",
    "deploy",
)
_ACCESS = "query { golOntologyCanManage(action: CREATE) }"
_INSPECT = """
query SciencePins($id:String!) {
  pipelineDefinition(pipelineId:$id) { pipelineId publishedRevisionId lifecycle }
  golOntologies(limit:100) { ontologyId activeGeneration }
  ontologyBindings(pipelineId:$id,limit:100) { pipelineId blockId ontologyId }
}
"""


class FixtureReview:
    """Check exact fixture bytes and ordered CAS commands before any mutation."""

    def __init__(
        self,
        tenant: str,
        window: OperationalWindow = OperationalWindow.QUARTER_HOUR,
    ) -> None:
        self._commitment = _APPROVED[window].get(tenant)
        self._tenant = tenant
        self._index = 0

    async def __call__(self, request: Review) -> bool:
        """Reject a changed tenant, draft, transition or absent revision."""
        content = request.draft.source + "\0" + request.draft.definition
        if (
            request.tenant != self._tenant
            or self._index >= len(_CHAIN)
            or _CHAIN[self._index] != request.action
            or sha256(content.encode()).hexdigest() != self._commitment
            or bool(request.revision)
            != (request.action not in ("save", "create"))
        ):
            return False
        self._index += 1
        return True


@dataclass(frozen=True, slots=True)
class Lane:
    """A session and immutable publication returned by the real Gateway."""

    tenant: str
    token: str = field(repr=False)
    revision: str
    ontology: str
    generation: str
    pipeline: str = _PIPELINE


@dataclass(frozen=True, slots=True)
class _Session:
    gateway: GatewayClient
    tenant: str
    token: str = field(repr=False)

    def __post_init__(self) -> None:
        claims = token_claims(self.token)
        if claims.tenant_id != self.tenant or claims.sub != UPLOADER_ID:
            raise PermissionError("Mismatched fixture token")

    async def execute(
        self, query: str, variables: dict[str, object]
    ) -> dict[str, object]:
        return await self.gateway.execute(self.token, query, variables)


def _grant(tenant: str, relation: str) -> RelationshipSpec:
    return RelationshipSpec("tenant", tenant, relation, "user", UPLOADER_ID)


async def _access(session: _Session, expected: bool) -> None:
    data = await session.execute(_ACCESS, {})
    if data.get("golOntologyCanManage") is not expected:
        raise PermissionError("Unexpected tenant authoring decision")


async def _challenge(
    scenario: GatewayScenario, own: _Session, peer: _Session
) -> None:
    grant = _grant(own.tenant, "administrator")
    await scenario.spicedb.delete(grant)
    try:
        if await scenario.spicedb.allowed(
            resource_type="tenant",
            resource_id=own.tenant,
            permission="create_ontology",
            user_id=UPLOADER_ID,
        ):
            raise PermissionError(
                "Administrator revocation did not take effect"
            )
        await _access(own, False)
        await _access(peer, True)
    finally:
        await scenario.spicedb.touch(grant)
    await _access(own, True)


async def _publish(
    session: _Session, dataset: str, window: OperationalWindow
) -> Lane:
    result = await deploy(
        session,
        dataset=dataset,
        tenant=session.tenant,
        review=FixtureReview(session.tenant, window),
        operational=window,
    )
    return Lane(
        session.tenant,
        session.token,
        result.revision,
        result.ontology_id,
        result.generation,
    )


async def _verify(session: _Session, own: Lane, peer: Lane) -> None:
    data = await session.execute(_INSPECT, {"id": _PIPELINE})
    entries = [
        require_mapping(item, "published ontology")
        for item in require_sequence(
            data.pop("golOntologies"), "tenant ontology inventory"
        )
    ]
    verify_publication(data, own.pipeline, own.revision, own.ontology)
    if any(entry.get("ontologyId") == peer.ontology for entry in entries) or [
        entry.get("activeGeneration")
        for entry in entries
        if entry.get("ontologyId") == own.ontology
    ] != [own.generation]:
        raise ValueError("Incorrect tenant ontology generation")


async def verify_pins(gateway: GatewayClient, left: Lane, right: Lane) -> None:
    """Check both published pipeline revisions and both active GOL generations."""
    for own, peer in ((left, right), (right, left)):
        session = _Session(
            gateway,
            own.tenant,
            authenticated_token(UPLOADER_ID, tenant_id=own.tenant),
        )
        await _verify(session, own, peer)


async def provision(
    scenario: GatewayScenario, window: OperationalWindow
) -> tuple[Lane, Lane]:
    """Challenge live revocation, publish both lanes and start pinned Vision."""
    gateway = scenario.gateway
    left = _Session(gateway, TENANT_ID, scenario.uploader_token)
    right = _Session(
        gateway, _OTHER, authenticated_token(UPLOADER_ID, tenant_id=_OTHER)
    )
    await scenario.spicedb.touch(
        _grant(_OTHER, "member"), _grant(_OTHER, "administrator")
    )
    for session in (left, right):
        await eventually(
            lambda token=session.token: gateway.gol_authoring_ready(token),
            timeout_seconds=90.0,
            description="Scientific authoring readiness",
        )
    await _challenge(scenario, left, right)
    await _challenge(scenario, right, left)
    a = await _publish(left, "causrca", window)
    b = await _publish(right, "rivers", window)
    if a.revision == b.revision or a.generation == b.generation:
        raise ValueError("Indistinguishable scientific publications")
    await _verify(left, a, b)
    await _verify(right, b, a)
    await scenario.environment.start_scientific_vision(
        {lane.tenant: lane.revision for lane in (a, b)}
    )
    return a, b
