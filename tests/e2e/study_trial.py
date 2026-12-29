"""Create the same signed adjusted study for disposable authority probes."""

from collections.abc import Mapping
from random import Random
from uuid import UUID

from assertions import require_mapping, require_sequence
from clients import PIPELINE_ID, TENANT_ID, CausalScope
from gateway_scenario import GatewayScenario
from pipeline_causal import run_causal_cohort
from pipeline_definition import pipeline_fixture
from pipeline_publication import start_streaming_pipeline
from study_checkpoint import Handoff
from study_evidence import project_study


def require_study_text(value: object) -> str:
    """Require a nonempty string without exposing the supplied value."""
    if not isinstance(value, str) or not value:
        raise AssertionError("Missing study recovery field")
    return value


def _recipient(
    scope: CausalScope, body: Mapping[str, object]
) -> tuple[str, str, UUID]:
    """Bind the one expected Kafka transfer before requesting a live permit."""
    (entry,) = require_sequence(body["effects"], "dispatch effects")
    effect = require_mapping(entry, "dispatch")
    binding = require_mapping(effect["handoff"], "recipient")
    source = require_study_text(body["sourceObjectId"])
    if (
        body["tenantId"] != scope.tenant
        or body["pipelineId"] != scope.pipeline
        or body["blockId"] != scope.step
        or binding["blockId"] != scope.step
        or not source.startswith(f"raw:{scope.tenant}/")
        or effect["target"] != scope.target
        or effect["operation"] != "transfer"
        or effect["destination"] != "kafka"
        or effect["purpose"] != "pipeline_dispatch"
    ):
        raise AssertionError("Unexpected causal handoff")
    return (
        require_study_text(body["pipelineRevisionId"]),
        source,
        UUID(require_study_text(binding["commandId"])),
    )


async def run_adjusted_study(
    scenario: GatewayScenario,
) -> tuple[Handoff, str, str]:
    """Return handoff, entity and cache key after verifying the signed projection."""
    scope = CausalScope()
    requested = False
    captured: list[tuple[str, str, UUID, object]] = []

    async def dispatch(
        phase: str, body: Mapping[str, object]
    ) -> Mapping[str, object]:
        nonlocal requested
        if phase != "effect" or "effects" not in body:
            return await scenario.environment.worker_request(phase, body)
        if requested:
            raise AssertionError("Unexpected causal handoff")
        revision, source, command = _recipient(scope, body)
        requested = True
        reply = await scenario.environment.worker_request(phase, body)
        if reply.get("allowed") is not True:
            raise AssertionError("Unexpected causal handoff")
        # The client owns settlement. Return even a malformed grant so its
        # receipt check runs inside the client's permit cleanup block.
        captured.append((revision, source, command, reply.get("receipts")))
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
    ((revision, source, command, receipts),) = captured
    (proof,) = require_sequence(receipts, "handoff")
    handoff = Handoff(
        scope.tenant,
        scope.pipeline,
        revision,
        scope.step,
        source,
        scope.target,
        command,
        require_study_text(proof),
    )
    await project_study(scenario, entity, signed)
    return handoff, entity, require_study_text(signed["cache_key"])
