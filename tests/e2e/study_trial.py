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


async def run_adjusted_study(
    scenario: GatewayScenario,
) -> tuple[Handoff, str, str]:
    """Return handoff, entity and cache key after verifying the signed projection."""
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
                    require_study_text(body["pipelineRevisionId"]),
                    scope.step,
                    require_study_text(body["sourceObjectId"]),
                    scope.target,
                    UUID(require_study_text(binding["commandId"])),
                    require_study_text(proof),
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
    return handoff, entity, require_study_text(signed["cache_key"])
