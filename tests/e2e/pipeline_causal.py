"""Bounded cohort and causal lineage against real Vision and Amarth."""

from __future__ import annotations

import asyncio
import json

from assertions import eventually, require_mapping
from clients import (
    OUTSIDER_ID,
    TENANT_ID,
    UPLOADER_ID,
    GatewayClient,
    PipelineExecutionError,
    SpiceDBProbe,
    WorkerRequest,
    capture_tempo_failure,
    consume_lineage,
    publish_causal_command,
    read_causal_cohort,
    read_causal_state,
    statuses_by_step,
    upload_presigned,
)

_CAUSAL_TRACE_ID = "42124a3e76ba4ef19303cb50267a8c2d"
_CAUSAL_LINEAGE_TIMEOUT_SECONDS = 600.0


async def exercise_causal_branch(
    gateway: GatewayClient,
    spicedb: SpiceDBProbe,
    token: str,
    authorize: WorkerRequest,
) -> None:
    """Runs real Amarth on Gateway observations resolved by native LI-ESKG."""
    first_source_key: str | None = None
    for index in range(36):
        cohort = "alpha" if index < 30 else "decoy"
        signal = (((index * 7) % 13) + 1) / 14.0
        preceding = ((((index - 1) * 7) % 13) + 1) / 14.0
        content = json.dumps(
            {
                "cohort": cohort,
                "signal": signal,
                "outcome": preceding,
                "decoy": index >= 30,
            },
            separators=(",", ":"),
        ).encode("utf-8")
        name = f"e2e-record-{index:02d}.txt"
        upload_data = await gateway.execute(
            token,
            "mutation { requestStagingUpload { uploadUrl stagingKey } }",
            trace_id=_CAUSAL_TRACE_ID if index == 0 else None,
        )
        staged = require_mapping(
            upload_data.get("requestStagingUpload"),
            "GraphQL requestStagingUpload",
        )
        upload_url = staged.get("uploadUrl")
        staging_key = staged.get("stagingKey")
        assert isinstance(upload_url, str) and upload_url, (
            "Missing staging upload URL"
        )
        assert isinstance(staging_key, str) and staging_key, (
            "Missing staging key"
        )
        await upload_presigned(upload_url, content)
        promoted = await gateway.execute(
            token,
            """
            mutation Promote($key: String!, $name: String!) {
              completeUpload(stagingKey: $key, targetName: $name)
            }
            """,
            {"key": staging_key, "name": name},
            trace_id=_CAUSAL_TRACE_ID if index == 0 else None,
        )
        nonce = staging_key.rsplit("/", 1)[-1]
        raw_key = f"{TENANT_ID}/raw/default/{nonce}/{name}"
        assert promoted.get("completeUpload") == raw_key
        if index == 0:
            first_source_key = raw_key
        await asyncio.sleep(1.0)
    alpha_entity = await eventually(
        read_causal_cohort,
        timeout_seconds=1800.0,
        description="30 concordant and 6 decoy Gateway observations",
        abort_on=(PipelineExecutionError,),
    )
    assert await spicedb.allowed(
        resource_type="entity_state",
        resource_id=f"{TENANT_ID}/{alpha_entity}",
        permission="view",
        user_id=UPLOADER_ID,
    )
    assert not await spicedb.allowed(
        resource_type="entity_state",
        resource_id=f"{TENANT_ID}/{alpha_entity}",
        permission="view",
        user_id=OUTSIDER_ID,
    )
    if first_source_key is None:
        raise AssertionError("The causal fixture has no admitted source")
    correlation_id = await publish_causal_command(
        alpha_entity,
        source_key=first_source_key,
        trace_id=_CAUSAL_TRACE_ID,
        authorize=authorize,
    )
    async with capture_tempo_failure(_CAUSAL_TRACE_ID):
        causal = await eventually(
            lambda: read_causal_state(
                alpha_entity, correlation_id=correlation_id
            ),
            timeout_seconds=300.0,
            description="real Amarth causal analysis of Gateway-derived entity",
            abort_on=(PipelineExecutionError,),
        )
    observation_count = causal.get("observation_count")
    assert type(observation_count) is int and observation_count >= 30
    entity_count = causal.get("entity_scope_size")
    assert type(entity_count) is int and entity_count == 1
    event_count = causal.get("event_scope_size")
    assert type(event_count) is int and event_count >= 30
    causal_links = causal.get("causal_links")
    assert type(causal_links) is int and causal_links >= 1
    assert type(causal.get("validated_effects")) is int
    assert causal.get("counterfactual_ready") is True
    async with capture_tempo_failure(_CAUSAL_TRACE_ID):
        lineage = await consume_lineage(
            {"causal": frozenset({"running", "completed"})},
            correlation_id,
            _CAUSAL_LINEAGE_TIMEOUT_SECONDS,
        )
    assert statuses_by_step(lineage).get("causal") == {
        "running",
        "completed",
    }
