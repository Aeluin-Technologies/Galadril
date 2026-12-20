"""One real Gateway-admitted observation through Vision and its GOL sink."""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from uuid import uuid5

import psycopg
import pytest
from assertions import eventually, require_mapping, require_sequence
from clients import (
    OUTSIDER_ID,
    PIPELINE_ID,
    POSTGRES_DSN,
    TENANT_ID,
    UPLOADER_ID,
    DerivedPipelineState,
    PipelineExecutionError,
    canonical_spicedb_object_id,
    consume_cpu_result,
    prepare_ray_journal,
    read_pipeline_state,
    vision_runtime_ready,
)
from empirical_data import load_retail_load_cohort, load_retail_rows
from environment import runfile
from galadril_pipeline.config import StepType
from galadril_pipeline.events import EventStatus, Failure, StepResult
from galadril_pipeline.telemetry_contract import VisionResourceClass
from gateway_scenario import GatewayScenario, gateway_scenario
from pipeline_publication import publish_fixture_pipeline
from pydantic import TypeAdapter, ValidationError
from vision_cpu_fixture import (
    VISION_DURABLE_CPU_GROUPS,
    VisionCpuMode,
    vision_cpu_configuration,
)
from vision_kafka_artifacts import stage_kafka_model
from vision_kafka_input import (
    MODEL_DIMENSIONS,
    MODEL_NAME,
    MODEL_VERSION,
    SCIENTIFIC_MODEL_NAME,
    kafka_pipeline_fixture,
    prepare_kafka_input,
)
from vision_kafka_load import run_rust_local_load

_STAGES = (
    ("infer", StepType.INFERENCE, VisionResourceClass.GPU),
    ("resolve", StepType.RESOLVE, VisionResourceClass.CPU),
    ("sink", StepType.SINK, VisionResourceClass.CPU),
)
_STORE_DIMENSIONS = 1024
_STORED_VECTOR = TypeAdapter(list[float])


@pytest.fixture
def anyio_backend() -> str:
    """Use the production asyncio backend."""
    return "asyncio"


def _decode_durable_failure(row: Sequence[object] | None) -> Failure | None:
    if row is None:
        return None
    (raw,) = row
    if not isinstance(raw, str) or len(raw) > 512:
        return None
    try:
        return Failure.model_validate_json(raw)
    except ValidationError:
        return None


async def _read_durable_failure(publication: str, step: str) -> Failure | None:
    try:
        async with await psycopg.AsyncConnection.connect(
            POSTGRES_DSN,
            connect_timeout=3,
            options="-c statement_timeout=3000",
        ) as connection:
            cursor = await connection.execute(
                """SELECT error FROM pipeline_executions
                   WHERE tenant_id = %s AND pipeline = %s AND step = %s
                     AND status = 'failed'
                   ORDER BY updated_at DESC LIMIT 1""",
                (TENANT_ID, publication, step),
            )
            row: tuple[object, ...] | None = await cursor.fetchone()
    except psycopg.Error:
        return None
    return _decode_durable_failure(row)


async def _observe_results(
    publication: str, source_key: str
) -> tuple[StepResult, StepResult, StepResult]:
    results: list[StepResult] = []
    offset = 0
    for step, step_type, lane in _STAGES:
        try:
            offset, result = await consume_cpu_result(
                offset, publication, source_key, step=step
            )
        except PipelineExecutionError as error:
            failure = await _read_durable_failure(publication, step)
            if failure is not None:
                error.add_note(
                    f"Vision {step} durable failure ({failure.phase.value}/{failure.code.value})"
                )
            raise
        if result.status is not EventStatus.COMPLETED:
            code = (
                result.failure.code.value if result.failure else result.status
            )
            pytest.fail(f"Vision {step} did not complete ({code})")

        source = require_mapping(result.output.get("record"), "result source")
        assert source.get("storage_path") == f"s3://lake/{source_key}"
        assert result.step_type is step_type
        assert result.resource_class is lane
        assert result.causation_id == result.command_id
        if results:
            previous = results[-1]
            assert result.correlation_id == previous.correlation_id
            assert result.command_id == uuid5(
                previous.command_id, f"step:{step}"
            )
        results.append(result)

    infer, resolve, sink = results
    assert len({result.event_id for result in results}) == len(_STAGES)
    assert require_mapping(sink.output.get("data"), "sink result") == {
        "persisted": True
    }
    return infer, resolve, sink


def _check_embedding(
    inference: StepResult, expected_stock: str
) -> tuple[float, ...]:
    data = require_mapping(inference.output.get("data"), "inference")
    assert data.get("model_name") == MODEL_NAME
    assert data.get("model_version") == MODEL_VERSION
    prediction = require_mapping(data.get("prediction"), "prediction")
    assert prediction.get("scientific_model") == SCIENTIFIC_MODEL_NAME
    assert prediction.get("embedding_dim") == MODEL_DIMENSIONS
    assert prediction.get("type") == "text"
    assert prediction.get("source_field") == expected_stock

    embedding = require_sequence(prediction.get("embedding"), "embedding")
    assert len(embedding) == MODEL_DIMENSIONS
    values: list[float] = []
    for value in embedding:
        assert isinstance(value, (int, float)) and not isinstance(value, bool)
        assert math.isfinite(value)
        values.append(float(value))
    assert math.isclose(math.hypot(*values), 1.0, rel_tol=1e-5)
    return tuple(values)


async def _verify_storage(
    state: DerivedPipelineState,
    results: tuple[StepResult, StepResult, StepResult],
    embedding: tuple[float, ...],
    source_key: str,
) -> None:
    inference, resolution, sink = results
    assert state.correlation_id == str(inference.correlation_id)
    (resolved,) = require_sequence(resolution.output.get("data"), "resolution")
    entity = require_mapping(resolved, "resolved entity")
    assert entity.get("resolved_entity_id") == state.entity_id
    record = require_mapping(sink.output.get("record"), "sink source")
    record_id = record.get("record_id")
    assert isinstance(record_id, str) and record_id

    # GOL instance IDs bind the admitted object and the local event identity.
    scope = hashlib.sha256(f"raw:{source_key}".encode()).hexdigest()
    local = hashlib.sha256(f"evt_{record_id}".encode()).hexdigest()
    stored_event_id = f"gol:{scope}:{local}"
    expected_results = {
        (result.step, str(result.command_id), "completed", str(result.event_id))
        for result in results
    }
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN, connect_timeout=3
    ) as connection:
        entries = await connection.execute(
            """SELECT step, command_id::text, status, result->>'event_id'
               FROM pipeline_executions
               WHERE tenant_id = %s AND pipeline = %s""",
            (TENANT_ID, inference.pipeline),
        )
        actual: Sequence[tuple[object, ...]] = await entries.fetchall()
        assert len(actual) == len(expected_results)
        assert set(actual) == expected_results

        storage = await connection.execute(
            """SELECT embedding.embedding::text,
                      embedding.metadata->>'model_name',
                      embedding.metadata->>'model_version'
               FROM entity_states AS state
               JOIN entity_embeddings AS embedding
                 ON embedding.tenant_id = state.tenant_id
                AND embedding.entity_id = state.entity_id
                AND embedding.metadata->>'event_id' = state.event_id
               WHERE state.tenant_id = %s AND state.event_id = %s
                 AND state.entity_id = %s AND state.state_type = 'E2E_OBSERVATION'""",
            (TENANT_ID, stored_event_id, state.entity_id),
        )
        rows: Sequence[tuple[object, ...]] = await storage.fetchall()

    _assert_stored_vector(rows, embedding)


def _assert_stored_vector(
    rows: Sequence[tuple[object, ...]], embedding: tuple[float, ...]
) -> None:
    assert len(rows) == 1
    stored, model, version = rows[0]
    assert isinstance(stored, str)
    assert (model, version) == (MODEL_NAME, MODEL_VERSION)
    # Checking the padded scientific vector ties the actual state to this inference.
    stored_vector = _STORED_VECTOR.validate_json(stored, strict=True)
    assert len(stored_vector) == _STORE_DIMENSIONS
    expected = embedding + (0.0,) * (_STORE_DIMENSIONS - len(embedding))
    for actual_value, expected_value in zip(
        stored_vector, expected, strict=True
    ):
        assert math.isclose(
            actual_value, expected_value, rel_tol=1e-6, abs_tol=1e-7
        )


async def _verify_authorization(
    scenario: GatewayScenario, state: DerivedPipelineState, source_key: str
) -> None:
    resource = f"{TENANT_ID}/{state.entity_id}"
    assert await scenario.spicedb.source_raw_id(
        state.entity_id
    ) == canonical_spicedb_object_id(source_key)
    assert await scenario.spicedb.allowed(
        resource_type="entity_state",
        resource_id=resource,
        permission="view",
        user_id=UPLOADER_ID,
    )
    assert not await scenario.spicedb.allowed(
        resource_type="entity_state",
        resource_id=resource,
        permission="view",
        user_id=OUTSIDER_ID,
    )


@pytest.mark.anyio
async def test_gateway_admitted_kafka_observation_reaches_durable_vision_sink() -> (
    None
):
    """Verify one authorized scientific observation and its durable graph effect."""
    mode = VisionCpuMode(os.environ["GALADRIL_E2E_VISION_CPU_MODE"])
    load = os.environ.get("GALADRIL_E2E_VISION_KAFKA_LOAD") == "1"
    if load and mode is not VisionCpuMode.LOCAL:
        raise ValueError("The durable CPU load scenario requires Rust Local")
    cohort = load_retail_load_cohort() if load else ()
    row = load_retail_rows()[0]
    async with gateway_scenario() as scenario:
        publication = await publish_fixture_pipeline(
            scenario, kafka_pipeline_fixture()
        )
        settings = vision_cpu_configuration(
            mode,
            TENANT_ID,
            PIPELINE_ID,
            publication.revision,
            durable_workload=True,
        )
        if (journal := settings.ray_journal) is not None:
            await prepare_ray_journal(
                database=journal.database,
                owner=journal.owner,
                password=journal.password,
                schema=runfile(
                    "platform/vision/rust/sql/ray_runtime_journal.sql"
                ).read_bytes(),
            )
        await stage_kafka_model()
        await scenario.environment.start_cpu_vision(settings)
        await eventually(
            lambda: vision_runtime_ready(VISION_DURABLE_CPU_GROUPS),
            timeout_seconds=300.0,
            description="Vision ingress, inference and sink consumers",
        )

        pipeline = f"{TENANT_ID}/{PIPELINE_ID}/{publication.revision}"
        async with prepare_kafka_input(
            scenario, publication.revision
        ) as fixture:
            if cohort:
                report = await run_rust_local_load(
                    scenario,
                    settings,
                    fixture,
                    pipeline,
                    cohort,
                    check_embedding=_check_embedding,
                    assert_vector=_assert_stored_vector,
                )
                artifact = (json.dumps(report, sort_keys=True) + "\n").encode()
                if output := os.environ.get("TEST_UNDECLARED_OUTPUTS_DIR"):
                    (Path(output) / "vision-kafka-load.json").write_bytes(
                        artifact
                    )
                print(
                    f"vision_kafka_load sha256={hashlib.sha256(artifact).hexdigest()} "
                    f"{artifact.decode().strip()}",
                    flush=True,
                )
                return
            prepared = await fixture.prepare(0, row)
            source_key = await fixture.send(prepared)
            assert source_key == prepared.source_key
            results = await _observe_results(pipeline, source_key)
            source = require_mapping(
                results[0].output.get("record"), "inference source"
            )
            payload = require_mapping(
                source.get("payload_ref"), "admitted payload"
            )
            assert payload.get("hash_algorithm") == "SHA256"
            assert payload.get("content_hash") == prepared.sha256
            assert not await scenario.environment.delivery_rejected()
            await fixture.replay_with_invalid_mac()
            await eventually(
                scenario.environment.delivery_rejected,
                timeout_seconds=30.0,
                description="Vision rejects a modified Intake delivery tag",
            )
        embedding = _check_embedding(results[0], row.stock_code)
        state = await eventually(
            read_pipeline_state,
            timeout_seconds=30.0,
            description="exact durable state and drained authorization outbox",
        )
        await _verify_storage(state, results, embedding, source_key)
        await _verify_authorization(scenario, state, source_key)
        await scenario.environment.assert_cpu_vision_stable(settings)

    proof = json.dumps(
        {
            "schema_version": 1,
            "mode": mode.value,
            "model": SCIENTIFIC_MODEL_NAME,
            "model_version": MODEL_VERSION,
            "dimensions": MODEL_DIMENSIONS,
            "observations": 1,
            "durable_ledger": True,
            "durable_embedding": True,
            "authorization_verified": True,
            "steps": [
                {
                    "step": result.step,
                    "command_id": str(result.command_id),
                    "event_id": str(result.event_id),
                }
                for result in results
            ],
        },
        sort_keys=True,
    )
    print(f"vision_kafka_smoke {proof}", flush=True)
    if output := os.environ.get("TEST_UNDECLARED_OUTPUTS_DIR"):
        (Path(output) / "vision-kafka-smoke.json").write_text(
            proof + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
