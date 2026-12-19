"""Authenticated Vision and Scribe inference against imported public weights."""

import asyncio
import hashlib
import json
import os
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

import aioboto3
import pytest
from assertions import (
    complete_tempo_trace,
    eventually,
    require_mapping,
    require_sequence,
)
from chatbot import disconnect_after_first_content, replay_generation_events
from clients import (
    ONTOLOGY_ID,
    PIPELINE_ID,
    TENANT_ID,
    UPLOADER_ID,
    RelationshipSpec,
    consume_cpu_result,
    consume_lineage,
    prepare_ray_journal,
    read_tempo_trace,
    vision_runtime_ready,
)
from environment import runfile
from galadril_pipeline.embedding_profiles import EmbeddingProfile
from galadril_pipeline.events import EventStatus
from galadril_pipeline.model_contracts import (
    EmbeddingOutput,
    GenerationOutput,
    ModelExecution,
    RerankingOutput,
)
from gateway_scenario import (
    GatewayScenario,
    gateway_scenario,
    require_nonempty_string_field,
)
from huggingface_hub import hf_hub_download
from model_admission import (
    CLOUD_TENANT,
    PRIVATE_TENANT,
    activate_tenant,
    check_credentials,
    model_field,
    save_profile,
)
from pipeline_ingestion import upload_fixture_text
from pipeline_publication import publish_fixture_pipeline
from profiles import Snapshot, local_profile, remote_profile, snapshots
from pydantic import JsonValue, TypeAdapter
from vision_cpu_fixture import (
    VISION_CPU_GROUPS,
    CpuStepProfile,
    VisionCpuConfiguration,
    VisionCpuMode,
    cpu_pipeline_fixture,
    vision_cpu_configuration,
)

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _download(pin: Snapshot, name: str, cache: str) -> str:
    path = hf_hub_download(
        repo_id=pin.repo,
        revision=pin.revision,
        filename=name,
        token=False,
        cache_dir=cache,
    )
    with Path(path).open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != pin.files[name]:
            raise ValueError("Unexpected upstream model digest")
    return path


async def _stage(pins: list[Snapshot], scope: str) -> None:
    with TemporaryDirectory() as cache:
        async with aioboto3.Session().client(
            "s3",
            endpoint_url="http://127.0.0.1:19000",
            aws_access_key_id="minioadmin",
            aws_secret_access_key="minioadmin",
            region_name="us-east-1",
        ) as client:
            for pin in pins:
                prefix = f"staging/{scope}/{pin.target().artifact.weights}/"
                for name in pin.files:
                    path = await asyncio.to_thread(_download, pin, name, cache)
                    await client.upload_file(
                        path, "models", prefix + pin.destination(name)
                    )
                await client.put_object(
                    Bucket="models",
                    Key=prefix + "manifest.json",
                    Body=pin.manifest,
                )


async def _start(
    scenario: GatewayScenario,
    cloud: GatewayScenario,
) -> tuple[str, str, VisionCpuConfiguration]:
    await cloud.spicedb.touch(
        RelationshipSpec(
            "ontology",
            f"{CLOUD_TENANT}/{ONTOLOGY_ID}",
            "parent",
            "tenant",
            CLOUD_TENANT,
        ),
        RelationshipSpec(
            "ontology",
            f"{CLOUD_TENANT}/{ONTOLOGY_ID}",
            "owner",
            "user",
            UPLOADER_ID,
        ),
    )
    graph = cpu_pipeline_fixture("[a-zA-Z0-9_-]+", PIPELINE_ID)
    graph["pipeline"] = [
        {
            "step": "infer",
            "type": "inference",
            "input_from": ["e2e_text"],
            "ontology_required": True,
            "params": {"gol_transfer_symbol_key": "e2e.lifecycle::E2EEntity"},
            "model_requirement": {
                "slot": "entity.embedding",
                "capability": "embedding",
            },
        }
    ]
    publication = await publish_fixture_pipeline(scenario, dict(graph))
    settings = vision_cpu_configuration(
        VisionCpuMode.RAY, TENANT_ID, PIPELINE_ID, publication.revision
    )
    other = await publish_fixture_pipeline(cloud, dict(graph))
    cloud_config = vision_cpu_configuration(
        VisionCpuMode.RAY,
        CLOUD_TENANT,
        PIPELINE_ID,
        other.revision,
        compiled_profiles=(CpuStepProfile("infer", "cloud-inference", "gpu"),),
    )
    settings.native.ingress["tenants"] = [TENANT_ID, CLOUD_TENANT]
    settings.native.profiles.update(cloud_config.native.profiles)
    publications = settings.native.worker["publications"]
    extra = cloud_config.native.worker["publications"]
    assert isinstance(publications, list) and isinstance(extra, list)
    publications.extend(extra)
    journal = settings.ray_journal
    assert journal is not None
    await prepare_ray_journal(
        database=journal.database,
        owner=journal.owner,
        password=journal.password,
        schema=runfile(
            "platform/vision/rust/sql/ray_runtime_journal.sql"
        ).read_bytes(),
    )
    runtime = settings.native.worker["runtime"]
    assert isinstance(runtime, dict)
    environment = runtime["environment"]
    assert isinstance(environment, dict)
    environment.update(
        GALADRIL_MODEL_RAY_BIND="127.0.0.1:8409",
        GALADRIL_MODEL_RAY_KEY_FILE="/run/model-secrets/ray-key",
        GALADRIL_MODEL_ARTIFACT_ROOT="/var/lib/galadril/model-snapshots",
        GALADRIL_MODEL_RAY_MAX_RESIDENTS="1",
        GALADRIL_MODEL_WORKLOAD_KEY_FILE="/run/model-secrets/vision-key",
        GALADRIL_MODEL_GATEWAY_URL="http://127.0.0.1:8081",
    )
    settings.compose["services"]["vision-cpu-worker"]["mem_limit"] = "9g"
    await scenario.environment.start_cpu_vision(settings)
    await eventually(
        lambda: vision_runtime_ready(VISION_CPU_GROUPS),
        timeout_seconds=300,
        description="Managed Ray worker on published revision",
    )
    await scenario.environment.wait_model_listener()

    return (
        f"{TENANT_ID}/{PIPELINE_ID}/{publication.revision}",
        f"{CLOUD_TENANT}/{PIPELINE_ID}/{other.revision}",
        settings,
    )


async def _pipeline(
    scenario: GatewayScenario, pipeline: str, offset: int
) -> tuple[int, str]:
    tenant = scenario.tenant_id
    key = await upload_fixture_text(
        scenario, b"Paris is the capital of France.", "e2e-record-01.txt"
    )
    try:
        following, result = await consume_cpu_result(
            offset, pipeline, key, tenant=tenant
        )
        if result.status is not EventStatus.COMPLETED:
            raise AssertionError(
                f"Rejected logical operation ({result.error_type})"
            )
    except Exception as error:
        diagnostics = await scenario.environment.intake_smoke_diagnostics()
        events = await scenario.environment.pipeline_failure_events()
        error.add_note(
            f"Intake stages {json.dumps(diagnostics, sort_keys=True)}"
        )
        error.add_note(
            f"Pipeline stages {[(event['code'], event.get('phase')) for event in events]}"
        )
        raise
    data = require_mapping(result.output.get("data"), "logical step")
    execution = ModelExecution.model_validate_json(
        json.dumps(data["model_execution"])
    )
    assert execution.tenant == tenant and execution.slot == "entity.embedding"
    if tenant == TENANT_ID:
        assert execution.origin == "platform" and execution.adapter == "qwen3"
        assert data.get("embedding_artifact_sha256")
        assert not data.get("embedding_remote_identity_sha256")
    else:
        assert (
            execution.origin == "tenant_default"
            and execution.adapter == "openai_embeddings"
        )
        assert data.get("embedding_remote_identity_sha256")
        assert not data.get("embedding_artifact_sha256")
        events = await consume_lineage(
            {"infer": frozenset({"accepted", "running", "completed"})},
            str(result.correlation_id),
            60.0,
            tenant=tenant,
        )
        (trace_id,) = {
            event["trace_id"]
            for event in events
            if isinstance(event.get("trace_id"), str)
        }
        assert isinstance(trace_id, str)

        async def sample() -> dict[str, object] | None:
            return complete_tempo_trace(
                await read_tempo_trace(trace_id),
                frozenset({"galadril-intake", "galadril-vision"}),
            )

        trace = await eventually(
            sample,
            timeout_seconds=90.0,
            description="Remote model lineage trace",
        )
        marker = scenario.environment.model_marker("embedding")
        if marker in result.model_dump_json() or marker in json.dumps(
            [events, trace]
        ):
            raise AssertionError("Provider marker in pipeline evidence")
    prediction = require_mapping(data["prediction"], "embedding output")
    assert (
        len(require_sequence(prediction["embedding"], "index vector")) == 1024
    )
    return following, require_nonempty_string_field(data, "embedding_profile")


async def _exercise(
    scenario: GatewayScenario,
    tenant: str,
    capability: str,
    inputs: dict[str, object],
    runtime: str,
) -> None:
    slot = (
        "scribe.generation"
        if capability == "generation"
        else "document." + capability
    )
    step = {"capability": capability, "slot": slot}
    calls: tuple[Literal["scribe", "vision-cpu-worker"], ...] = (
        "vision-cpu-worker",
        "scribe",
    )
    receipts: list[ModelExecution] = []
    for service in calls:
        response = await scenario.environment.call_model(
            service, {"scope": dict(step, tenant=tenant), "input": inputs}
        )
        assert "error" not in response, (
            service,
            capability,
            response.get("error"),
            response.get("listener"),
        )
        receipt = ModelExecution.model_validate_json(
            json.dumps(response["execution"])
        )
        assert receipt.tenant == tenant and receipt.adapter == runtime
        assert receipt.origin == (
            "platform"
            if tenant == TENANT_ID
            else "tenant_binding"
            if capability == "generation"
            else "tenant_default"
        )
        receipts.append(receipt)
        output = json.dumps(
            require_mapping(response["output"], "inference result")
        )
        if capability == "generation":
            assert (
                "paris"
                in GenerationOutput.model_validate_json(output).text.lower()
            )
        elif capability == "embedding":
            vectors = EmbeddingOutput.model_validate_json(output).vectors
            assert (
                len(vectors) == 2
                and len(vectors[0]) == 1024
                and vectors[0] != vectors[1]
            )
            if runtime == "openai_embeddings":
                assert vectors[0][0] == vectors[1][1] == 1.0
        else:
            scores = RerankingOutput.model_validate_json(output).scores
            assert len(scores) == 2 and scores[0] > scores[1]
    assert receipts[0].execution_id != receipts[1].execution_id
    assert receipts[0].profile_revision == receipts[1].profile_revision
    assert receipts[0].contract_sha256 == receipts[1].contract_sha256


async def _chat(scenario: GatewayScenario, token: str) -> None:
    created = await scenario.gateway.execute(
        token,
        'mutation { createConversation(title: "Private generation") { conversationId } }',
    )
    conversation = require_mapping(
        created["createConversation"], "conversation"
    )
    turn = await disconnect_after_first_content(
        token,
        require_nonempty_string_field(conversation, "conversationId"),
        "Reply with the single word Paris.",
    )

    async def completed() -> str | None:
        events = [
            require_mapping(event, "generation event")
            for event in await replay_generation_events(
                scenario.gateway, token, turn
            )
        ]
        if not events or events[-1]["kind"] != "completed":
            return None
        return "".join(
            str(event["content"])
            for event in events
            if event["kind"] == "content"
        )

    answer = await eventually(
        completed,
        timeout_seconds=60.0,
        description="Persisted tenant generation",
    )
    assert answer.strip() == "Paris"


async def test_real_model_runtime() -> None:
    """A single Ray driver, no external inference credentials or paid API calls."""
    async with gateway_scenario(
        tenant_aliases=(CLOUD_TENANT, PRIVATE_TENANT)
    ) as scenario:
        api = await activate_tenant(scenario, CLOUD_TENANT)
        cloud = replace(scenario, uploader_token=api, tenant_id=CLOUD_TENANT)
        private = await activate_tenant(scenario, PRIVATE_TENANT)
        remote_only = os.getenv("GALADRIL_E2E_REMOTE_PIPELINE") == "1"
        connection, profile = remote_profile(
            embedding_endpoint="https://embeddings.example.test:8443/v1"
        )
        if not remote_only:
            platform = snapshots()
            await _stage(platform, "platform")
            await save_profile(
                scenario,
                scenario.uploader_token,
                local_profile(platform),
                platform=True,
            )
        await save_profile(scenario, api, profile)
        pipeline, other_pipeline, settings = await _start(scenario, cloud)
        texts = ["Paris is the capital of France.", "A banana is yellow."]
        rank: dict[str, object] = {
            "query": "What is the capital of France?",
            "documents": texts,
        }
        prompt: dict[str, object] = {
            "messages": [
                {"role": "user", "content": "Reply with the single word Paris."}
            ],
            "temperature": 0.0,
            "max_tokens": 20,
        }
        offset = 0
        local_space: str | None = None
        if not remote_only:
            await _exercise(
                scenario, TENANT_ID, "embedding", {"texts": texts}, "qwen3"
            )
            offset, local_space = await _pipeline(scenario, pipeline, 0)
            await _exercise(scenario, TENANT_ID, "reranking", rank, "bge")
            await _exercise(
                scenario, TENANT_ID, "generation", prompt, "llama-gguf"
            )

        async def embedding_calls() -> None:
            await _exercise(
                scenario,
                CLOUD_TENANT,
                "embedding",
                {"texts": texts},
                "openai_embeddings",
            )
            _, remote_space = await _pipeline(cloud, other_pipeline, offset)
            assert remote_space != local_space
            (binding,) = require_sequence(profile["bindings"], "cloud binding")
            pair = EmbeddingProfile.model_validate(
                require_mapping(binding, "embedding binding")[
                    "embedding_profile"
                ]
            )
            assert remote_space == pair.space_id
            response = await scenario.environment.call_model(
                "scribe",
                {
                    "scope": {
                        "tenant": CLOUD_TENANT,
                        "capability": "embedding",
                        "slot": "entity.embedding",
                    },
                    "input": {
                        "texts": ["Paris"],
                        "purpose": "entity",
                        "query": True,
                        "execution_id": pair.query.execution_id,
                    },
                },
            )
            query = EmbeddingOutput.model_validate_json(
                json.dumps(response["output"])
            )
            assert (
                query.encoder == pair.query
                and query.profile_id == pair.query.execution_id
            )

            # Without a sink there are no indexed rows. Searching that space must
            # avoid a second provider call, as verified by the usage counters.
            search = await scenario.gateway.execute(
                api,
                """query($space:String!){
                  searchEmbeddings(queryText:"Paris",embeddingProfile:$space,modality:"text",k:1){
                    entityId embeddingProfile
                  }
                }""",
                {"space": remote_space},
            )
            assert search["searchEmbeddings"] == []

        async def rotated_call() -> None:
            response = await scenario.environment.call_model(
                "vision-cpu-worker",
                {
                    "scope": {
                        "tenant": CLOUD_TENANT,
                        "capability": "embedding",
                        "slot": "document.embedding",
                    },
                    "input": {"texts": ["rotated"]},
                },
            )
            assert "output" in response, (
                "The new revision must authorize the next operation"
            )
            proof = EmbeddingOutput.model_validate_json(
                json.dumps(response["output"])
            )
            assert (
                proof.encoder is not None
                and proof.encoder.remote_identity_sha256
            )

        await check_credentials(
            scenario,
            api,
            private,
            connection,
            authorized=embedding_calls,
            after_rotation=rotated_call,
        )
        refused = await scenario.environment.call_model(
            "scribe",
            {
                "scope": {
                    "tenant": CLOUD_TENANT,
                    "capability": "embedding",
                    "slot": "document.embedding",
                },
                "input": {"texts": texts},
            },
        )
        assert refused == {"error": "Model execution unavailable"}
        plan = await model_field(
            scenario,
            api,
            'query{resolveModel(capability:"embedding",slot:"document.embedding")}',
            "resolveModel",
        )
        assert (
            plan["provider"] == "openai" and plan["remote_weights_unverified"]
        )
        if not remote_only:
            await _stage(snapshots(tenant=True), "tenants/" + PRIVATE_TENANT)
        mistral, replacement = remote_profile(
            private_endpoint="https://mistral.example.test:8443/v1",
            include_local_ranker=not remote_only,
        )
        await save_profile(scenario, private, replacement)
        if not remote_only:
            await _exercise(
                scenario, PRIVATE_TENANT, "reranking", rank, "qwen-reranker"
            )

        async def chat_calls() -> None:
            await _exercise(
                scenario, PRIVATE_TENANT, "generation", prompt, "mistral_chat"
            )
            await _chat(scenario, private)

        await check_credentials(
            scenario,
            private,
            api,
            mistral,
            capability="generation",
            authorized=chat_calls,
        )
        for token, count in (
            (scenario.uploader_token, 0 if remote_only else 3),
            (private, 1 if remote_only else 2),
            (api, 1),
        ):
            data = await scenario.gateway.execute(token, "query{modelUsage}")
            summary = TypeAdapter(JsonValue).validate_json(
                require_nonempty_string_field(data, "modelUsage")
            )
            rows = require_sequence(summary, "tenant usage")
            assert len(rows) == count
            for entry in rows:
                row = require_mapping(entry, "workload pair")
                assert row["requests"] == (
                    6
                    if token == api
                    else 3
                    if row["capability"] == "embedding"
                    or row["provider"] == "mistral"
                    else 2
                )
                assert row["errors"] == (1 if token == api else 0)
                if token == api:
                    assert row["provider"] == "openai" and row["tokens"] == 20
                elif token == private and row["capability"] == "generation":
                    assert row["provider"] == "mistral" and row["tokens"] == 27
                else:
                    assert row["provider"] == "ray"
                assert row["cost"] is None
        await scenario.environment.assert_cpu_vision_stable(settings)


if __name__ == "__main__":
    raise SystemExit(
        pytest.main([__file__, "--import-mode=importlib", "--capture=no"])
    )
