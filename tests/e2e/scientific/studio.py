"""Authenticated Studio probes for the disposable scientific deployment."""

from collections.abc import Mapping
from typing import TYPE_CHECKING

from authentication import (
    authenticated_token,
    browser_cookie_snapshot,
    token_claims,
)
from browser import run_browser_suite
from pydantic import BaseModel, ConfigDict, Field

from scientific.gateway import Deployment, Gateway

if TYPE_CHECKING:
    from scientific.outcomes import Outcome

_SAVE = """
mutation ScientificDashboard($id:String!, $definition:String!) {
  saveAnalyticalDashboard(id:$id, definition:$definition, shared:false)
}
"""


class _Definition(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)
    title: str


class _Saved(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)
    id: str
    definition: _Definition
    revision: str = Field(min_length=1)
    owned: bool
    shared: bool
    previous: None


def saved_revision(
    response: Mapping[str, object], dashboard: str, ontology: str
) -> str:
    """Reject reused, foreign and shared dashboards before opening Studio."""
    raw = response.get("saveAnalyticalDashboard")
    if not isinstance(raw, str):
        raise ValueError("Missing scientific dashboard")
    item = _Saved.model_validate_json(raw)
    if (
        item.id != dashboard
        or not item.owned
        or item.shared
        or item.definition.title != f"Scientific {ontology}"
    ):
        raise ValueError("Unexpected scientific dashboard")
    return item.revision


async def verify_studio(
    gateway: Gateway,
    pin: Deployment,
    source: str,
    outcome: "Outcome",
    peer_ontology: str,
) -> None:
    """Save a private view and verify its pinned projection in real Chromium.

    Use the same dashboard ID as the acquisition source, allowing identical
    local identifiers across tenants. Each call needs a fresh trial source.
    """
    token = authenticated_token(pin.user, tenant_id=pin.tenant)
    claims = token_claims(token)
    lane = outcome.lane
    if (
        (claims.sub, claims.tenant_id) != (pin.user, pin.tenant)
        or (lane.tenant, lane.pipeline, lane.revision, lane.ontology)
        != (pin.tenant, pin.pipeline, pin.revision, pin.ontology)
        or not peer_ontology
        or peer_ontology == pin.ontology
        or not outcome.readings
    ):
        raise ValueError("Invalid Studio lane or missing reading")
    result = await gateway.execute(
        token, _SAVE, {"id": source, "definition": outcome.definition}
    )
    revision = saved_revision(result, source, pin.ontology)
    reading = outcome.readings[0]
    await run_browser_suite(
        "scientific-live.spec.ts",
        {
            "cookies": browser_cookie_snapshot(pin.user, pin.tenant),
            "tenant": pin.tenant,
            "user": pin.user,
            "source": source,
            "pipeline": pin.pipeline,
            "publication": pin.revision,
            "ontology": pin.ontology,
            "peer": peer_ontology,
            "revision": revision,
            "generation": lane.generation,
            "snapshot": outcome.pins[0],
            "event": reading.event,
            "coordinate": reading.coordinate,
        },
    )
