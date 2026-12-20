"""One read-only site-local Intake and Vision ingress proof with the real stack."""

from __future__ import annotations

import json
import sys
from uuid import uuid4

import httpx
import pytest
from assertions import eventually
from clients import (
    GATEWAY_URL,
    PIPELINE_ID,
    TENANT_ID,
    UPLOADER_ID,
    consume_cpu_ingress,
    gateway_tls_context,
    vision_runtime_ready,
)
from galadril_plugin_runtime.ingestion import (
    IngestionClient,
    IngestionError,
    IngestionRoute,
    IngestionSettings,
)
from gateway_scenario import gateway_scenario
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
            deployment = IngestionSettings(
                gateway_url=GATEWAY_URL,
                storage_origins=(GATEWAY_URL.removesuffix("/graphql"),),
                tenant_id=TENANT_ID,
                subject=UPLOADER_ID,
                group_id="default",
                route=IngestionRoute(
                    pipeline_id=PIPELINE_ID,
                    revision_id=publication.revision,
                    source_id="e2e_text",
                ),
            )

            async def credential() -> str:
                return scenario.uploader_token

            request_id = uuid4()
            payload = b'{"customer_id":1042,"source_row":1}'
            async with httpx.AsyncClient(
                verify=gateway_tls_context(), trust_env=False
            ) as http:
                client = IngestionClient(deployment, http, credential)

                async def submit(body: bytes) -> str:
                    return (
                        await client.upload(
                            body,
                            name="e2e-record.txt",
                            content_type="text/plain",
                            request_id=request_id,
                        )
                    ).key

                source_key = await submit(payload)
                assert await submit(payload) == source_key
                with pytest.raises(IngestionError):
                    await submit(payload + b" ")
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
