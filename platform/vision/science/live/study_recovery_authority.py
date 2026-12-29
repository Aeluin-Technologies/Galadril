"""Live transfer authorization and exact recovery of a persisted Vision study."""

import sys
from collections.abc import Mapping
from dataclasses import replace
from uuid import UUID

import psycopg
import pytest
from assertions import eventually
from clients import (
    PIPELINE_ID,
    POSTGRES_DSN,
    TENANT_ID,
    UPLOADER_ID,
    RelationshipSpec,
    WorkerRequest,
    fetch_probe_rows,
)
from environment import CommandFailure
from gateway_scenario import GatewayScenario, gateway_scenario
from study_checkpoint import Handoff, LedgerRow
from study_trial import require_study_text, run_adjusted_study


@pytest.fixture
def anyio_backend() -> str:
    """Use the production event loop."""
    return "asyncio"


async def _read(handoff: Handoff, key: str) -> LedgerRow:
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


async def _refused(
    call: WorkerRequest, phase: str, body: Mapping[str, object]
) -> None:
    try:
        await call(phase, body)
    except CommandFailure as error:
        if str(error).rstrip().endswith(f"GOL worker {phase} returned 403"):
            return
        raise AssertionError("Expected an explicit Gateway refusal") from None
    raise AssertionError("Unexpected authorization")


async def _context(
    call: WorkerRequest, handoff: Handoff, restore: Mapping[str, object]
) -> dict[str, object]:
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


def _transfer(context: Mapping[str, object], target: str) -> dict[str, object]:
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


async def _authorize(
    call: WorkerRequest, context: Mapping[str, object], target: str
) -> None:
    decision = await call("effect", _transfer(context, target))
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


async def _executable(scenario: GatewayScenario) -> bool:
    return await scenario.spicedb.allowed(
        resource_type="pipeline",
        resource_id=f"{TENANT_ID}/{PIPELINE_ID}",
        permission="execute",
        user_id=UPLOADER_ID,
    )


@pytest.mark.anyio
async def test_study_recovery_authority() -> None:
    """Reauthorize the exact checkpoint and each subsequent release."""
    async with gateway_scenario() as scenario:
        handoff, _, key = await run_adjusted_study(scenario)
        row = await _read(handoff, key)
        restore = handoff.restore(row)
        call = scenario.environment.worker_request
        assert await _executable(scenario)
        await _authorize(
            call, await _context(call, handoff, restore), handoff.target
        )
        for wrong in (
            handoff.restore(replace(row, wire=row.wire + " ")),
            replace(handoff, proof=handoff.proof + " ").restore(row),
            {**restore, "tenantId": "isolated_e2e_tenant"},
        ):
            await _refused(call, "runtime", wrong)

        await scenario.environment.restart_upload_gateway()
        await eventually(
            lambda: scenario.gateway.gol_authoring_ready(
                scenario.uploader_token
            ),
            timeout_seconds=90,
            description="Gateway after study publication",
        )
        context = await _context(call, handoff, restore)
        grants = tuple(
            RelationshipSpec("tenant", TENANT_ID, role, "user", UPLOADER_ID)
            for role in ("administrator", "member")
        )
        try:
            for grant in grants:
                await scenario.spicedb.delete(grant)
            assert not await _executable(scenario)
            await _refused(call, "effect", _transfer(context, handoff.target))
            await _refused(call, "runtime", restore)
        finally:
            await scenario.spicedb.touch(*grants)
        assert await _executable(scenario)
        await _authorize(
            call, await _context(call, handoff, restore), handoff.target
        )
        if await _read(handoff, key) != row:
            raise AssertionError("Restore changed a persisted execution")


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
