"""Live transfer authorization and exact recovery of a persisted Vision study."""

import sys
from collections.abc import Mapping
from dataclasses import replace
from random import Random
from uuid import UUID

import psycopg
import pytest
from assertions import eventually, require_mapping, require_sequence
from clients import (
    PIPELINE_ID,
    POSTGRES_DSN,
    TENANT_ID,
    UPLOADER_ID,
    CausalScope,
    RelationshipSpec,
    WorkerRequest,
    fetch_probe_rows,
)
from environment import CommandFailure
from gateway_scenario import GatewayScenario, gateway_scenario
from pipeline_causal import run_causal_cohort
from pipeline_definition import pipeline_fixture
from pipeline_publication import start_streaming_pipeline
from study_checkpoint import Handoff, LedgerRow
from study_evidence import project_study


@pytest.fixture
def anyio_backend() -> str:
    """Use the production event loop."""
    return "asyncio"


def _text(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise AssertionError("Missing study recovery field")
    return value


async def _run_trial(scenario: GatewayScenario) -> tuple[Handoff, str]:
    captured: list[Handoff] = []

    async def dispatch(
        phase: str, body: Mapping[str, object]
    ) -> Mapping[str, object]:
        reply = await scenario.environment.worker_request(phase, body)
        if phase == "effect" and "effects" in body:
            (entry,) = require_sequence(body["effects"], "dispatch effects")
            effect = require_mapping(entry, "dispatch")
            binding = require_mapping(effect["handoff"], "recipient")
            (proof,) = require_sequence(reply.get("receipts"), "handoff")
            scope = CausalScope()
            if (
                body["tenantId"] != scope.tenant
                or body["pipelineId"] != scope.pipeline
                or body["blockId"] != scope.step
                or binding["blockId"] != scope.step
                or effect["target"] != scope.target
                or reply.get("allowed") is not True
            ):
                raise AssertionError("Unexpected causal handoff")
            captured.append(
                Handoff(
                    scope.tenant,
                    scope.pipeline,
                    _text(body["pipelineRevisionId"]),
                    scope.step,
                    _text(body["sourceObjectId"]),
                    scope.target,
                    UUID(_text(binding["commandId"])),
                    _text(proof),
                )
            )
        return reply

    def evidence(index: int) -> dict[str, float]:
        rng = Random(3781 + index)
        z = rng.gauss(0, 1)
        x = z / 2 + rng.gauss(0, 1)
        return {"z": z, "x": x, "y": x + z + rng.gauss(0, 0.01)}

    design: dict[str, object] = {
        "version": 1,
        "control": 0,
        "intervention": 1,
        "treatment": "x",
        "outcome": "y",
        "variables": [
            {"name": n, "feature": f"E2E_OBSERVATION.{n}"} for n in "zxy"
        ],
        "graphs": [
            {
                "name": "adjusted",
                "edges": [
                    {"source": u, "target": v} for u, v in ("zx", "zy", "xy")
                ],
                "assumptions": [
                    "linear_additive",
                    "independent_errors",
                    "causal_sufficiency",
                ],
            }
        ],
        "scales": [1],
        "discovery_lag": 0,
        "resamples": 64,
        "seed": 0,
    }
    await start_streaming_pipeline(
        scenario,
        definition=pipeline_fixture(
            TENANT_ID, PIPELINE_ID, investigation=design
        ),
    )
    entity, signed = await run_causal_cohort(
        scenario.gateway,
        scenario.spicedb,
        scenario.uploader_token,
        dispatch,
        evidence=evidence,
    )
    (handoff,) = captured
    await project_study(scenario, entity, signed)
    return handoff, _text(signed["cache_key"])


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
    tenant, route, revision, step, command, wire, checkpoint = map(_text, row)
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
        "admission": _text(authorization.get("admission")),
    }
    lease = await call(
        "runtime", {**resource, "metadataTarget": handoff.target}
    )
    if lease.get("tenantId") != handoff.tenant:
        raise AssertionError("Wrong lease tenant")
    return {
        **resource,
        "contextId": _text(lease.get("contextId")),
        "generationId": _text(lease.get("generationId")),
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
            "completion": _text(decision.get("permit")),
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
        handoff, key = await _run_trial(scenario)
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
