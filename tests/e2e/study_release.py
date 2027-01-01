"""Shared checks on the live ledger and the sealed transfer."""

from collections.abc import Mapping
from uuid import UUID

import psycopg
from clients import (
    PIPELINE_ID,
    POSTGRES_DSN,
    TENANT_ID,
    UPLOADER_ID,
    WorkerRequest,
    fetch_probe_rows,
)
from environment import CommandFailure
from gateway_scenario import GatewayScenario
from study_checkpoint import Handoff, LedgerRow
from study_trial import require_study_text


async def read_ledger(handoff: Handoff, key: str) -> LedgerRow:
    """Locate just the completed command for a separately authorized restore."""
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as conn:
        cursor = await conn.execute(
            """
            SELECT tenant_id, pipeline, publication_revision, step, command_id,
                   result_wire, result_checkpoint
            FROM public.pipeline_executions
            WHERE tenant_id=%s AND command_id=%s AND step=%s
              AND status='completed' AND sink_effect_committed
              AND result #>> '{output,data,cache_key}' = %s
              AND result_wire::jsonb = result
            LIMIT 2
            """,
            (handoff.tenant, str(handoff.command), handoff.step, key),
        )
        (row,) = await fetch_probe_rows(cursor)
    tenant, route, revision, step, command, wire, checkpoint = map(
        require_study_text, row
    )
    domain, pipeline, pin = route.split("/")
    if (tenant, revision) != (domain, pin):
        raise AssertionError("Study route changed")
    return LedgerRow(
        tenant, pipeline, revision, step, UUID(command), wire, checkpoint
    )


async def require_denial(
    call: WorkerRequest, phase: str, body: Mapping[str, object]
) -> None:
    """Require a refusal at the requested phase, excluding transport errors."""
    try:
        await call(phase, body)
    except CommandFailure as error:
        if str(error).rstrip().endswith(f"GOL worker {phase} returned 403"):
            return
        raise AssertionError("Expected an explicit Gateway refusal") from None
    raise AssertionError("Unexpected authorization")


async def restore_context(
    call: WorkerRequest, handoff: Handoff, restore: Mapping[str, object]
) -> dict[str, object]:
    """Restore only the original transfer under a new live lease."""
    authorization = await call("runtime", restore)
    resource = {
        **handoff.resource(),
        "admission": require_study_text(authorization.get("admission")),
    }
    lease = await call(
        "runtime", {**resource, "metadataTarget": handoff.target}
    )
    if lease.get("tenantId") != handoff.tenant:
        raise AssertionError("Wrong lease tenant")
    return {
        **resource,
        "contextId": require_study_text(lease.get("contextId")),
        "generationId": require_study_text(lease.get("generationId")),
    }


def transfer_request(
    context: Mapping[str, object], target: str
) -> dict[str, object]:
    """Build the unchanged transfer probe without dispatching a message."""
    return {
        **context,
        "effects": [
            {
                "operation": "transfer",
                "target": target,
                "destination": "kafka",
                "purpose": "pipeline_dispatch",
            }
        ],
    }


async def authorize_transfer(
    call: WorkerRequest, context: Mapping[str, object], target: str
) -> None:
    """Obtain and return a permit without a second broker delivery."""
    decision = await call("effect", transfer_request(context, target))
    if decision.get("allowed") is not True:
        raise AssertionError("Expected a live transfer permit")
    # Probe authorization only. No second broker send is performed.
    settled = await call(
        "effect",
        {
            **context,
            "completion": require_study_text(decision.get("permit")),
            "succeeded": False,
        },
    )
    if settled.get("allowed") is not True:
        raise AssertionError("Gateway did not settle the unused permit")


async def can_execute(scenario: GatewayScenario) -> bool:
    """Observe execution rights independently of the checkpoint."""
    return await scenario.spicedb.allowed(
        resource_type="pipeline",
        resource_id=f"{TENANT_ID}/{PIPELINE_ID}",
        permission="execute",
        user_id=UPLOADER_ID,
    )


async def require_transfer_refusal(
    call: WorkerRequest, context: Mapping[str, object], target: str
) -> None:
    """Reject an unexpected grant, settling it without transfer."""
    try:
        decision = await call("effect", transfer_request(context, target))
    except CommandFailure as error:
        if str(error).rstrip().endswith("GOL worker effect returned 403"):
            return
        raise AssertionError("Missing explicit transfer refusal") from None
    if decision.get("allowed") is True:
        settled = await call(
            "effect",
            {
                **context,
                "completion": require_study_text(decision.get("permit")),
                "succeeded": False,
            },
        )
        if settled.get("allowed") is not True:
            raise AssertionError("Cannot settle unexpected permit")
    raise AssertionError("Unexpected transfer response")
