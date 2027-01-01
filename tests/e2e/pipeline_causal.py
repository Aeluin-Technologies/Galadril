"""Bounded cohort and causal lineage against real Vision and Amarth."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from functools import partial

from assertions import (
    eventually,
    require_json_object,
    require_mapping,
    require_sequence,
)
from clients import (
    OUTSIDER_ID,
    TENANT_ID,
    UPLOADER_ID,
    CausalSkipped,
    GatewayClient,
    GraphQLOperationError,
    PipelineExecutionError,
    SourceObservation,
    SpiceDBProbe,
    WorkerRequest,
    capture_tempo_failure,
    causal_upload_committed,
    consume_lineage,
    publish_causal_command,
    read_causal_cohort,
    read_causal_state,
    stage_upload,
    statuses_by_step,
    verify_source_times,
)
from pipeline_measurements import capture

_CAUSAL_TRACE_ID = "42124a3e76ba4ef19303cb50267a8c2d"
_CAUSAL_LINEAGE_TIMEOUT_SECONDS = 600.0


async def exercise_causal_branch(
    gateway: GatewayClient,
    spicedb: SpiceDBProbe,
    token: str,
    authorize: WorkerRequest,
    *,
    outsider_token: str,
    measured: bool = False,
) -> None:
    """Runs real Amarth on Gateway observations resolved by native LI-ESKG."""
    alpha_entity, causal = await run_causal_cohort(
        gateway, spicedb, token, authorize, measured=measured
    )
    observation_count = causal.get("observation_count")
    assert type(observation_count) is int and observation_count >= 30
    entity_count = causal.get("entity_scope_size")
    assert type(entity_count) is int and entity_count == 1
    event_count = causal.get("event_scope_size")
    assert type(event_count) is int and event_count >= 30
    causal_links = causal.get("causal_links")
    assert type(causal_links) is int and 1 <= causal_links <= 2
    validated = causal.get("validated_effects")
    assert type(validated) is int and 0 <= validated <= 1
    # In this two-feature cohort, two links imply delayed feedback.
    if causal_links == 2:
        assert validated == 0
    assert causal.get("counterfactual_ready") is False
    estimates = require_sequence(causal.get("root_estimates"), "Root estimates")
    assert len(estimates) == causal_links
    for row in estimates:
        estimate = require_mapping(row, "Lagged dependency")
        assert estimate.get("supports_counterfactual") is False
        lag = estimate.get("time_lag_seconds")
        assert type(lag) is int or type(lag) is float
        assert 1 <= lag <= 10 and int(lag) == lag
    await _verify_causal_snapshot(
        gateway, token, outsider_token, alpha_entity, causal
    )
    if measured:
        print(
            "E2E measured cohort",
            observation_count,
            causal_links,
            validated,
            flush=True,
        )


async def run_causal_cohort(
    gateway: GatewayClient,
    spicedb: SpiceDBProbe,
    token: str,
    authorize: WorkerRequest,
    *,
    subjects: int = 30,
    evidence: Callable[[int], dict[str, float]] | None = None,
    on_subject: Callable[[str, bytes], None] | None = None,
    measured: bool = False,
) -> tuple[str, dict[str, object]]:
    """Submit subjects and six decoys, then resolve one signed analysis.

    The optional fixture-owner callback observes only successfully promoted
    subject keys and their original immutable upload bytes. It grants no access.
    """
    deadline = time.monotonic() + 1800.0
    if measured and (subjects != 30 or evidence is not None):
        raise ValueError("Measured witness requires the original cohort")

    def value(index: int) -> float:
        return (((index * 7) % 13) + 1) / 14.0

    def observe(index: int) -> bytes:
        cohort = "alpha" if index < subjects else "decoy"
        signal = value(index)
        preceding = value(index - 1)
        return json.dumps(
            {
                "cohort": cohort,
                "signal": signal,
                "outcome": preceding,
                "decoy": index >= subjects,
                **({"measurements": evidence(index)} if evidence else {}),
            },
            separators=(",", ":"),
        ).encode("utf-8")

    samples = await capture(subjects + 6, observe) if measured else ()
    expected: dict[str, SourceObservation] = {}
    first_source_key: str | None = None
    for index in range(subjects + 6):
        content = samples[index].content if measured else observe(index)
        suffix = "json" if measured else "txt"
        name = f"e2e-record-{index:02d}.{suffix}"
        staging_key = await stage_upload(
            gateway,
            token,
            content,
            name,
            mime="application/json" if measured else "text/plain",
            trace_id=_CAUSAL_TRACE_ID if index == 0 else None,
        )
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
        if on_subject is not None and index < subjects:
            on_subject(raw_key, content)
        if measured:
            sample = samples[index]
            expected[f"s3://lake/{raw_key}"] = SourceObservation(
                sample.digest,
                sample.utc_ms,
                "alpha" if index < subjects else "decoy",
                value(index),
                value(index - 1),
            )
        if index == 0:
            first_source_key = raw_key
        # Separate event-time buckets and bound outstanding source authority
        # independently of the speed of the Vision workers.
        await asyncio.sleep(1.0)
        await eventually(
            partial(causal_upload_committed, raw_key),
            timeout_seconds=deadline - time.monotonic(),
            description=f"causal sink and grants for observation {index + 1}",
            abort_on=(PipelineExecutionError,),
        )
    alpha_entity = await eventually(
        lambda: read_causal_cohort(subjects=subjects, measured=measured),
        timeout_seconds=deadline - time.monotonic(),
        description=f"{subjects} concordant and 6 decoy Gateway observations",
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
    if measured:
        await verify_source_times(expected)
        print("E2E verified source clocks", len(expected), flush=True)
        print("E2E verified state projections", len(expected), flush=True)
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
            abort_on=(CausalSkipped, PipelineExecutionError),
        )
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
    return alpha_entity, causal


async def _verify_causal_snapshot(
    gateway: GatewayClient,
    token: str,
    outsider_token: str,
    entity: str,
    signed: dict[str, object],
) -> None:
    """Compare the authorized analytical projection to the exact Amarth run."""
    query = """
        query CausalSnapshot($definition: String!, $known: String) {
            analyticalSnapshot(definition: $definition, known: $known)
        }
    """
    definition = json.dumps(
        {
            "version": 1,
            "title": "Causal evidence",
            "sources": [
                {
                    "id": "analysis",
                    "label": "Analysis",
                    "grain": "entity",
                    "input": {
                        "kind": "causal",
                        "ids": [entity],
                        "fields": [
                            "samples=observation_count",
                            "links=causal_links",
                        ],
                    },
                }
            ],
            "fields": [
                {
                    "id": "samples",
                    "source": "analysis",
                    "label": "Samples",
                    "kind": "integer",
                },
                {
                    "id": "links",
                    "source": "analysis",
                    "label": "Links",
                    "kind": "integer",
                },
            ],
            "measures": [
                {
                    "id": "observations",
                    "label": "Observations",
                    "source": "analysis",
                    "field": "samples",
                    "role": "causal",
                    "op": "max",
                }
            ],
            "widgets": [
                {
                    "id": "summary",
                    "title": "Observations",
                    "kind": "metric",
                    "rows": [],
                    "columns": [],
                    "measures": ["observations"],
                }
            ],
        }
    )
    data = await gateway.execute(token, query, {"definition": definition})
    payload = data.get("analyticalSnapshot")
    assert isinstance(payload, str)
    snapshot = require_json_object(payload, "Causal snapshot")
    sources = require_mapping(snapshot.get("sources"), "Analytical sources")
    analysis = require_mapping(sources.get("analysis"), "Causal projection")
    assert analysis.get("ids") == [entity]
    assert analysis.get("rows") == [
        {
            "samples": str(signed["observation_count"]),
            "links": str(signed["causal_links"]),
        }
    ]
    pin = analysis.get("snapshot")
    assert isinstance(pin, str) and len(pin) == 64
    try:
        await gateway.execute(
            outsider_token,
            query,
            {"definition": definition, "known": json.dumps({"analysis": pin})},
        )
    except GraphQLOperationError as error:
        error.require_forbidden(["analyticalSnapshot"])
    else:
        raise AssertionError(
            "A known snapshot bypassed causal evidence authorization"
        )
