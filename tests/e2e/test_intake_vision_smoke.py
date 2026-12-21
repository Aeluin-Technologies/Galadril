"""Compare isolated Intake engines through the real Vision command boundary."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from time import monotonic
from uuid import uuid4

import httpx
import pytest
from assertions import eventually
from clients import (
    GATEWAY_URL,
    PIPELINE_ID,
    TENANT_ID,
    UPLOADER_ID,
    CpuIngressEvidence,
    consume_cpu_ingress,
    delivery_settled,
    foreign_object_copy,
    gateway_tls_context,
    notification_boundary,
    read_tempo_trace,
    vision_runtime_ready,
)
from galadril_plugin_runtime.ingestion import (
    IngestionClient,
    IngestionError,
    IngestionRoute,
    IngestionSettings,
)
from gateway_scenario import (
    GatewayScenario,
    gateway_scenario,
    revoke_fixture_admin,
)
from intake_telemetry import require_intake_trace
from pipeline_ingestion import upload_fixture_text
from pipeline_publication import (
    FixturePublication,
    publish_fixture_pipeline,
    race_fixture_publication,
)
from vision_cpu_fixture import (
    VISION_CPU_GROUPS,
    VisionCpuMode,
    cpu_pipeline_fixture,
    vision_cpu_configuration,
)
from vision_cpu_load import sample_vision_cgroups

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    """Use the production asyncio backend."""
    return "asyncio"


async def _committed(scenario: GatewayScenario, end: int) -> int:
    async def progress() -> int | None:
        group = await scenario.environment.intake_group_state()
        offset = group.get("committed_offset", -1)
        return offset if offset >= end else None

    return await eventually(
        progress,
        timeout_seconds=90.0,
        description="Intake acknowledged through the selected notification",
    )


async def _measure(
    scenario: GatewayScenario,
    client: IngestionClient,
    engine: str,
    pipeline: str,
    previous: CpuIngressEvidence,
) -> tuple[CpuIngressEvidence, str]:
    """Observe the same sequential release-to-command workload on each engine."""
    samples: list[float] = []
    broker_samples: list[int] = []
    warmup = 4
    count = 32

    async def sample(
        index: int, last: CpuIngressEvidence
    ) -> tuple[CpuIngressEvidence, str]:
        payload = f'{{"customer_id":1042,"source_row":{index + 100}}}'
        content = payload.encode("ascii")
        before = monotonic()
        key = (
            await client.upload(
                content,
                name=f"e2e-record-{index:02}.txt",
                content_type="text/plain",
                request_id=uuid4(),
            )
        ).key
        proof = await consume_cpu_ingress(
            pipeline, key, content, cloud_events=engine != "rust", previous=last
        )
        elapsed = monotonic() - before
        assert proof.raw_offset == last.raw_offset + 1
        assert proof.raw_schema_id == last.raw_schema_id
        assert proof.command_offset == last.command_offset + 1
        await eventually(
            lambda: delivery_settled(TENANT_ID, key),
            timeout_seconds=30.0,
            description="Gateway closed publication after broker delivery",
        )
        if index >= warmup:
            samples.append(elapsed)
            broker_samples.append(proof.broker_ms)

        return proof, key

    for index in range(warmup):
        previous, _ = await sample(index, previous)
    containers = await scenario.environment.cpu_vision_container_ids(
        ("intake",)
    )
    async with sample_vision_cgroups(containers) as usage:
        started = monotonic()
        key = ""
        for index in range(warmup, warmup + count):
            previous, key = await sample(index, previous)
        await _committed(scenario, previous.notification_offset + 1)
        duration = monotonic() - started
    assert (
        await scenario.environment.cpu_vision_container_ids(("intake",))
        == containers
    )
    ordered = sorted(samples)
    ordered_broker = sorted(broker_samples)
    report = {
        "engine": engine,
        "warmup": warmup,
        "count": count,
        "concurrency": 1,
        "verified_objects_per_second": count / duration,
        "upload_to_observed_command_seconds": samples,
        "notification_to_raw_timestamp_delta_ms": broker_samples,
        "upload_percentiles_seconds": {
            str(p): ordered[(p * count + 99) // 100 - 1] for p in (50, 95, 99)
        },
        "broker_percentiles_ms": {
            str(p): ordered_broker[(p * count + 99) // 100 - 1]
            for p in (50, 95, 99)
        },
        "intake_cgroup": usage(),
        "duration_seconds": duration,
    }
    encoded = json.dumps(report, sort_keys=True)
    print(f"Intake qualification {encoded}", flush=True)
    if output := os.environ.get("TEST_UNDECLARED_OUTPUTS_DIR"):
        (Path(output) / f"intake-{engine}.json").write_text(
            encoded + "\n", encoding="utf-8"
        )
    return previous, key


async def _publication_race(
    scenario: GatewayScenario,
    client: IngestionClient,
    proof: CpuIngressEvidence,
    publication: FixturePublication,
) -> None:
    """Hold an admitted upload while two publishers contend for the same head."""
    environment = scenario.environment
    await environment.set_intake_running(running=False)
    queued = await client.upload(
        b'{"customer_id":1042,"source_row":998}',
        name="e2e-record-98.txt",
        content_type="text/plain",
        request_id=uuid4(),
    )
    pending = await eventually(
        lambda: notification_boundary(queued.key, proof),
        timeout_seconds=30.0,
        description="Pinned upload queued before competing publications",
        abort_on=(AssertionError,),
    )
    replacement = await race_fixture_publication(
        scenario,
        dict(cpu_pipeline_fixture(TENANT_ID, PIPELINE_ID)),
        publication.head,
    )
    assert replacement.revision != publication.revision
    started = monotonic()
    await environment.set_intake_running(running=True)
    await _committed(scenario, pending)
    elapsed = monotonic() - started
    assert await delivery_settled(TENANT_ID, queued.key) is None
    await notification_boundary(queued.key, proof)
    print(
        f"Intake stale publication refused restart_to_commit_s={elapsed:.3f}",
        flush=True,
    )


async def _require_telemetry(
    scenario: GatewayScenario, proof: CpuIngressEvidence, engine: str
) -> None:
    _, trace_id, parent, _ = proof.traceparent.split("-")

    async def connected() -> bool:
        trace = await read_tempo_trace(trace_id)
        if trace is None:
            return False
        require_intake_trace(trace, engine, trace_id, parent)
        return True

    await eventually(
        connected,
        timeout_seconds=60.0,
        description="Bronze Kafka handoff in Tempo",
    )
    await scenario.environment.require_intake_metrics()


async def _isolation_and_recovery(
    scenario: GatewayScenario,
    proof: CpuIngressEvidence,
    source_key: str,
) -> None:
    """Poison one offset, repair storage and revoke before queued work resumes."""
    environment = scenario.environment
    candidate = os.environ["GALADRIL_E2E_INTAKE"] != "rust"
    poisoned = await environment.intake_checkpoint() if candidate else None
    async with foreign_object_copy(source_key) as foreign:
        boundary = await eventually(
            lambda: notification_boundary(foreign, proof),
            timeout_seconds=30.0,
            description="Foreign copy appeared on the input log",
            abort_on=(AssertionError,),
        )

        async def restarted() -> bool:
            state = await environment.intake_process_state()
            restarts = state.get("restart_count")
            return isinstance(restarts, int) and restarts > 0

        await eventually(
            restarted,
            timeout_seconds=60.0,
            description="Intake failed closed on copied delegation",
        )
        progress = await environment.intake_group_state()
        assert (
            proof.notification_offset < progress["committed_offset"] < boundary
        )
        await notification_boundary(foreign, proof)

    await _committed(scenario, boundary)
    if poisoned is not None:
        await environment.require_intake_metrics(
            ("inspect", "retry"), checkpoint=poisoned
        )
    await environment.set_intake_running(running=False)
    payload = b'{"customer_id":1042,"source_row":999}'
    queued = await upload_fixture_text(
        scenario,
        payload,
        "e2e-record-99.txt",
        check_upload_boundaries=True,
    )
    pending = await eventually(
        lambda: notification_boundary(queued, proof),
        timeout_seconds=30.0,
        description="Promoted notification during consumer outage",
        abort_on=(AssertionError,),
    )
    await revoke_fixture_admin(scenario)
    for resource, identifier in (
        ("tenant", TENANT_ID),
        ("group", f"{TENANT_ID}/default"),
    ):
        assert not await scenario.spicedb.allowed(
            resource_type=resource,
            resource_id=identifier,
            permission="ingest",
            user_id=UPLOADER_ID,
        )
    revoked = await environment.intake_checkpoint() if candidate else None
    await environment.set_intake_running(running=True)
    await _committed(scenario, pending)
    assert await delivery_settled(TENANT_ID, queued) is None
    if revoked is not None:
        await environment.require_intake_metrics(
            ("read", "denied"), checkpoint=revoked
        )
    await notification_boundary(queued, proof)
    print("Intake isolation, offset recovery and revocation passed", flush=True)


async def test_promoted_source_admits_one_vision_command() -> None:
    """Verify live Gateway promotion, Intake acknowledgement and GOL admission."""
    engine = os.environ["GALADRIL_E2E_INTAKE"]
    assert engine in ("rust", "native", "jvm")
    qualify = os.environ["GALADRIL_E2E_INTAKE_PROFILE"] == "qualification"
    async with gateway_scenario(
        tenant_aliases=("isolated_e2e_tenant",) if qualify else ()
    ) as scenario:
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
                pipeline = f"{TENANT_ID}/{PIPELINE_ID}/{publication.revision}"
                proof = await consume_cpu_ingress(
                    pipeline, source_key, payload, cloud_events=engine != "rust"
                )
                if qualify:
                    proof, source_key = await _measure(
                        scenario, client, engine, pipeline, proof
                    )
                committed_offset = await _committed(
                    scenario, proof.notification_offset + 1
                )
                assert await scenario.environment.intake_process_state() == {
                    "status": "running",
                    "exit_code": 0,
                    "restart_count": 0,
                    "oom_killed": False,
                }
                await scenario.environment.assert_cpu_vision_stable()
                await _require_telemetry(scenario, proof, engine)
                print(
                    f"Intake to Vision proof for {engine} "
                    f"notification_offset={proof.notification_offset}, "
                    f"committed_offset={committed_offset}, "
                    f"raw_schema_id={proof.raw_schema_id}, "
                    f"command_offset={proof.command_offset}",
                    flush=True,
                )
                if qualify:
                    await _publication_race(
                        scenario, client, proof, publication
                    )
            if qualify:
                await _isolation_and_recovery(scenario, proof, source_key)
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
