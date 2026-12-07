"""One read-only site-local Intake and Vision ingress proof with the real stack."""

from __future__ import annotations

import json
import sys

import pytest
from assertions import eventually
from clients import (
    PIPELINE_ID,
    TENANT_ID,
    consume_cpu_ingress,
    vision_runtime_ready,
)
from gateway_scenario import gateway_scenario
from pipeline_ingestion import upload_fixture_text
from pipeline_publication import publish_fixture_pipeline
from vision_cpu_fixture import (
    VISION_CPU_GROUPS,
    VisionCpuMode,
    cpu_pipeline_fixture,
    vision_cpu_configuration,
)

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    """Use the production asyncio backend."""
    return "asyncio"


async def test_promoted_source_admits_one_vision_command() -> None:
    """Verify live Gateway promotion, Intake acknowledgement and GOL admission."""
    async with gateway_scenario() as scenario:
        try:
            publication = await publish_fixture_pipeline(
                scenario, dict(cpu_pipeline_fixture(TENANT_ID, PIPELINE_ID))
            )
            settings = vision_cpu_configuration(
                VisionCpuMode.LOCAL,
                TENANT_ID,
                PIPELINE_ID,
                publication.revision,
            )
            await scenario.environment.start_cpu_vision(settings)
            await eventually(
                lambda: vision_runtime_ready(VISION_CPU_GROUPS),
                timeout_seconds=300.0,
                description="Rust Vision ingress and inference consumers",
            )
            source_key = await upload_fixture_text(
                scenario,
                b'{"customer_id":1042,"source_row":1}',
                "e2e-record.txt",
            )
            proof = await consume_cpu_ingress(
                f"{TENANT_ID}/{PIPELINE_ID}/{publication.revision}", source_key
            )

            async def intake_acknowledged() -> int | None:
                group = await scenario.environment.intake_group_state()
                committed = group.get("committed_offset", -1)
                return (
                    committed if committed > proof.notification_offset else None
                )

            committed_offset = await eventually(
                intake_acknowledged,
                timeout_seconds=30.0,
                description="Intake committed the observed S3 notification",
            )
            assert await scenario.environment.intake_process_state() == {
                "status": "running",
                "exit_code": 0,
                "restart_count": 0,
                "oom_killed": False,
            }
            await scenario.environment.assert_cpu_vision_stable()
            print(
                f"Intake to Vision proof: notification_offset={proof.notification_offset}, "
                f"committed_offset={committed_offset}, raw_schema_id={proof.raw_schema_id}, "
                f"command_offset={proof.command_offset}",
                flush=True,
            )
        except Exception as error:
            evidence = await scenario.environment.intake_smoke_diagnostics()
            error.add_note(
                f"Intake failure evidence: {json.dumps(evidence, sort_keys=True)}"
            )
            raise


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
