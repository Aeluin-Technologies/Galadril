"""Unit tests for actor-local command contract enforcement."""

import asyncio
import sys
from collections.abc import Mapping
from threading import Event
from typing import Never, cast
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
import structlog
from galadril_inference.common.types import PredictionRequest, PredictionResult
from galadril_ontology import (
    GolDenied,
    GolLease,
    GolRequest,
    GolRuntimeManager,
    GolUnavailable,
)
from galadril_pipeline.config import PipelineStep, StepType
from galadril_pipeline.events import PipelineCommand, ResourceClass
from galadril_plugins import PluginScope
from galadril_vision.actors.processor import (
    CommandProcessingError,
    VisionCommandProcessor,
)
from galadril_vision.adapters import builtin
from galadril_vision.adapters.builtin import (
    BuiltinAdapterFactory,
    BuiltinStepAdapter,
    IdentityRuntimeState,
)
from galadril_vision.application.execution import StepHandler
from galadril_vision.common.config import (
    PipelineStepConfig,
    PostgresConnectorConfig,
    VisionConfig,
)
from galadril_vision.identity.licorne import LicorneActorRuntime
from pydantic import JsonValue


class _Gateway:
    async def open(self, request: GolRequest, admission: str) -> GolLease:
        assert admission == "test-admission"
        return GolLease(
            tenantId=request.tenant_id,
            ontologyId="test",
            ontologyVersion="1.0.0",
            sourceRevision="s",
            generationId="g",
            contextId="server-context",
        )

    async def resume(self, *_args: object, **_kwargs: object) -> Never:
        raise AssertionError("Unexpected lineage resumption")

    def protected(self, *_args: object, **_kwargs: object) -> Never:
        raise AssertionError("Unexpected protected effect")

    def authorized_reads(self, *_args: object, **_kwargs: object) -> Never:
        raise AssertionError("Unexpected state read")


def _admitted_runtime() -> GolRuntimeManager:
    """Unit handler composition uses a preauthorized transport fixture."""
    return GolRuntimeManager(_Gateway())


def _config() -> VisionConfig:
    """Creates a minimal DBT pipeline without external runtime calls."""
    return VisionConfig.model_validate(
        {
            "name": "vision",
            "connectors": {
                "kafka": {
                    "brokers": ["localhost:9092"],
                    "schema_registry": "http://localhost:8081",
                    "consumer_group": "test",
                },
                "s3": {
                    "endpoint": "http://localhost:9000",
                    "access_key": "test",
                    "secret_key": "test",
                    "region": "us-east-1",
                    "bucket": "raw",
                },
                "postgres": {
                    "database": "test",
                    "host": "localhost:5432",
                    "user": "test",
                    "password": "test",
                },
                "spicedb": {
                    "endpoint": "localhost:50051",
                    "token": "test",
                },
            },
            "pipeline": [
                {
                    "step": "transform",
                    "type": "dbt",
                    "input_from": ["source"],
                }
            ],
            "sources": [
                {
                    "id": "source",
                    "topic": "raw",
                    "match_pattern": ".*",
                    "schema_path": "schema.avsc",
                }
            ],
        }
    )


def test_cancelled_inference_drains_native_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        release = Event()

        class FailedPrediction:
            def predict(self, request: object) -> object:
                loop.call_soon_threadsafe(started.set)
                assert release.wait(5)
                raise RuntimeError("Native inference failed")

        async def get_engine(**_options: object) -> FailedPrediction:
            return FailedPrediction()

        monkeypatch.setattr(builtin, "get_inference_engine", get_engine)

        config = _config()
        adapter = BuiltinStepAdapter(config)
        step = PipelineStep.model_validate(
            {"step": "infer", "type": "inference", "model": "fixture"}
        )
        command = PipelineCommand(
            admission="test-admission",
            correlation_id=uuid4(),
            pipeline=config.name,
            tenant_id="tenant_a",
            step="infer",
            step_type=StepType.INFERENCE,
            resource_class=ResourceClass.CPU,
            payload={"record": {"raw_payload": {"content": "fixture"}}},
        )

        execution = asyncio.create_task(adapter.execute(command, step))
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            execution.cancel()
            await asyncio.sleep(0)
            assert not execution.done()
        finally:
            release.set()

        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(execution, timeout=5)

    asyncio.run(run())


@pytest.mark.parametrize(
    ("key", "admitted"),
    [
        ("tenant_a/raw/camera/frame.jpg", True),
        ("tenant_b/raw/camera/frame.jpg", False),
        ("tenant_b/raw/fixture", False),
        ("raw/tenant_a/camera/frame.jpg", False),
        ("raw/TENANT_A/camera/frame.jpg", False),
        ("TENANT_A/raw/camera/frame.jpg", False),
    ],
)
def test_raw_object_partition_is_checked_before_connecting(
    monkeypatch: pytest.MonkeyPatch, key: str, admitted: bool
) -> None:
    class StorageAdmitted(Exception):
        pass

    def connect(**_options: object) -> Never:
        raise StorageAdmitted

    monkeypatch.setattr(builtin, "S3Client", connect)
    config = _config()
    adapter = BuiltinStepAdapter(config)
    step = PipelineStep.model_validate(
        {"step": "infer", "type": "inference", "model": "fixture"}
    )
    command = PipelineCommand(
        admission="test-admission",
        correlation_id=uuid4(),
        pipeline=config.name,
        tenant_id="tenant_a",
        step="infer",
        step_type=StepType.INFERENCE,
        resource_class=ResourceClass.CPU,
        payload={
            "record": {"storage_path": f"s3://{config.raw_store.bucket}/{key}"}
        },
    )

    if admitted:
        with pytest.raises(StorageAdmitted):
            asyncio.run(adapter.execute(command, step))
    else:
        with pytest.raises(CommandProcessingError, match="tenant partition"):
            asyncio.run(adapter.execute(command, step))


def test_inference_projects_the_event_in_output_without_mutating_the_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Model:
        def predict(self, request: PredictionRequest) -> PredictionResult:
            assert request.features.get("text") == "fixture"
            return PredictionResult(
                model_name="fixture",
                model_version="1",
                prediction={"gol_event_value": {"kind": "Observation"}},
            )

    async def get_engine(**_options: object) -> Model:
        return Model()

    monkeypatch.setattr(builtin, "get_inference_engine", get_engine)
    config = _config()
    adapter = BuiltinStepAdapter(config)
    step = PipelineStep.model_validate(
        {"step": "infer", "type": "inference", "model": "fixture"}
    )
    command = PipelineCommand(
        admission="test-admission",
        correlation_id=uuid4(),
        pipeline=config.name,
        tenant_id="tenant_a",
        step="infer",
        step_type=StepType.INFERENCE,
        resource_class=ResourceClass.CPU,
        payload={"record": {"raw_payload": {"text": "fixture"}}},
    )

    output = asyncio.run(adapter.execute(command, step))

    assert output["record"] == {
        "raw_payload": {"text": "fixture"},
        "gol_value": {"kind": "Observation"},
    }
    assert command.payload == {"record": {"raw_payload": {"text": "fixture"}}}


@pytest.mark.parametrize("threshold", [0.0, None, {"invalid": True}])
def test_resolve_validates_and_preserves_threshold(
    monkeypatch: pytest.MonkeyPatch,
    threshold: JsonValue,
) -> None:
    config = _config()
    resolve = AsyncMock(return_value=[[{"resolved_entity_id": "entity"}]])
    native = MagicMock()
    monkeypatch.setattr(builtin, "resolve_entities_batch", resolve)
    monkeypatch.setattr(builtin, "LicorneActorRuntime", native)
    step = PipelineStep.model_validate(
        {
            "step": "resolve",
            "type": "resolve",
            "params": {"threshold": threshold},
        }
    )
    command = PipelineCommand(
        correlation_id=uuid4(),
        tenant_id="tenant_a",
        pipeline=config.name,
        step=step.step,
        step_type=StepType.RESOLVE,
        resource_class=ResourceClass.CPU,
        payload={"record": {"record_id": "record"}, "data": {"model": "face"}},
    )
    adapter = BuiltinStepAdapter(config)

    if isinstance(threshold, dict):
        with pytest.raises(
            CommandProcessingError, match="threshold must be numeric"
        ):
            asyncio.run(adapter.execute(command, step))
        native.assert_not_called()
        resolve.assert_not_awaited()
        return

    expected = (
        config.identity_resolution.vector_similarity_midpoint
        if threshold is None
        else threshold
    )
    for _ in range(2):
        result = asyncio.run(adapter.execute(command, step))
        assert result["data"] == [{"resolved_entity_id": "entity"}]

    native.assert_called_once_with(config.identity_resolution)
    assert resolve.await_count == 2
    for call in resolve.await_args_list:
        assert call.kwargs["threshold"] == expected
        assert call.kwargs["tenant_ids"] == ["tenant_a"]


def test_causal_step_rejects_missing_outcome_before_opening_storage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    causal_runner = MagicMock()
    monkeypatch.setitem(
        sys.modules, "galadril_vision.causal.runner", causal_runner
    )
    storage = AsyncMock(return_value=(object(), object(), object()))
    monkeypatch.setattr(builtin, "get_pg_stores", storage)
    config = _config()
    step = PipelineStep.model_validate({"step": "causal", "type": "causal"})
    command = PipelineCommand(
        correlation_id=uuid4(),
        tenant_id="tenant_a",
        pipeline=config.name,
        step=step.step,
        step_type=StepType.CAUSAL,
        resource_class=ResourceClass.CAUSAL,
    )

    with pytest.raises(
        CommandProcessingError, match="requires amarth_target_outcome"
    ):
        asyncio.run(BuiltinStepAdapter(config).execute(command, step))

    storage.assert_not_awaited()


def test_causal_step_passes_command_target_and_actor_storage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, graph, spec = object(), object(), object()
    storage = AsyncMock(return_value=(client, object(), graph))
    build_spec = MagicMock(return_value=spec)
    run = AsyncMock(return_value={"status": "success"})
    create_runner = MagicMock(return_value=MagicMock(run=run))
    monkeypatch.setattr(builtin, "get_pg_stores", storage)
    monkeypatch.setitem(
        sys.modules,
        "galadril_vision.causal.runner",
        MagicMock(
            AmarthCausalRunner=create_runner,
            build_slice_spec_from_step_params=build_spec,
        ),
    )
    config = _config()
    step = PipelineStep.model_validate(
        {
            "step": "causal",
            "type": "causal",
            "params": {
                "target": "entity:default",
                "amarth_target_outcome": "confidence",
            },
        }
    )
    command = PipelineCommand(
        correlation_id=uuid4(),
        tenant_id="tenant_a",
        pipeline=config.name,
        step=step.step,
        step_type=StepType.CAUSAL,
        resource_class=ResourceClass.CAUSAL,
        payload={"target": "entity:requested"},
    )

    result = asyncio.run(BuiltinStepAdapter(config).execute(command, step))

    assert result == {"data": {"status": "success"}}
    build_spec.assert_called_once_with(
        {"target": "entity:requested", "amarth_target_outcome": "confidence"}
    )
    create_runner.assert_called_once_with(
        pg=client,
        graph=graph,
        tenant_id="tenant_a",
        spec=spec,
        target_outcome="confidence",
        window_size="14D",
    )
    run.assert_awaited_once()


@pytest.mark.parametrize("configured", [False, True])
def test_sink_preserves_event_provenance_and_selector_defaults(
    monkeypatch: pytest.MonkeyPatch, configured: bool
) -> None:
    persist = AsyncMock(return_value=[True])
    monkeypatch.setattr(builtin, "sink_to_db_batch", persist)
    config = _config()
    selectors = {
        "gol_symbol_key": "test::Entity",
        "gol_event_symbol_key": "test::Event",
        "gol_edge_symbol_key": "test::Edge",
        "gol_entity_state_symbol_key": "test::State",
        "gol_embedding_symbol_key": "test::Embedding",
    }
    parameters = {
        **selectors,
        "entity_type": "Person",
        "modality": "text",
        "edge_type": "RELATED",
        "state_type": "observed",
    }
    step = PipelineStep.model_validate(
        {
            "step": "persist",
            "type": "sink",
            "params": parameters if configured else {},
        }
    )
    record: dict[str, JsonValue] = {"gol_value": {"kind": "Observation"}}
    if configured:
        record.update(
            record_id="record",
            source="camera",
            event_type="Frame",
            raw_payload={"frame": 1},
        )
    command = PipelineCommand(
        correlation_id=uuid4(),
        tenant_id="tenant_a",
        pipeline=config.name,
        step=step.step,
        step_type=StepType.SINK,
        resource_class=ResourceClass.CPU,
        payload={"record": record, "data": [{"resolved_entity_id": "entity"}]},
    )

    result = asyncio.run(BuiltinStepAdapter(config).execute(command, step))

    assert result == {"record": record, "data": {"persisted": True}}
    (call,) = persist.await_args_list
    assert call.kwargs["tenant_ids"] == ["tenant_a"]
    assert call.kwargs["event_values"] == [{"kind": "Observation"}]
    assert call.kwargs["record_ids"] == [
        "record" if configured else str(command.event_id)
    ]
    assert call.kwargs["sources"] == ["camera" if configured else "unknown"]
    assert call.kwargs["event_types"] == [
        "Frame" if configured else "Observation"
    ]
    assert call.kwargs["raw_payloads"] == [{"frame": 1} if configured else {}]
    for key, default in {
        "entity_type": "ENTITY",
        "modality": "data",
        "edge_type": "APPEARS_IN",
        "state_type": "observation",
    }.items():
        assert call.kwargs[key] == (parameters[key] if configured else default)
    for key, value in selectors.items():
        assert call.kwargs[key] == (value if configured else None)


def test_sink_rejects_non_object_resolution_before_persistence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject malformed resolved entries at the command boundary."""
    persist = AsyncMock(return_value=[True])
    monkeypatch.setattr(builtin, "sink_to_db_batch", persist)
    config = _config()
    step = PipelineStep.model_validate({"step": "persist", "type": "sink"})
    command = PipelineCommand(
        correlation_id=uuid4(),
        tenant_id="tenant_a",
        pipeline=config.name,
        step=step.step,
        step_type=StepType.SINK,
        resource_class=ResourceClass.CPU,
        payload={
            "record": {"record_id": "record", "gol_value": {}},
            "data": [{"resolved_entity_id": "entity"}, 17],
        },
    )

    with pytest.raises(CommandProcessingError, match="JSON array of objects"):
        asyncio.run(BuiltinStepAdapter(config).execute(command, step))

    persist.assert_not_awaited()


def test_builtin_capabilities_do_not_require_a_plugin_binding() -> None:
    from galadril_plugins import PluginRegistry

    config = _config().model_dump()
    sources = cast("list[dict[str, object]]", config["sources"])
    steps = cast("list[dict[str, object]]", config["pipeline"])
    sources[0].update(
        capability_id="core.input.kafka", capability_version="1.0.0"
    )
    steps[0].update(
        type="sink",
        capability_id="core.output.eskg",
        capability_version="1.0.0",
        params={
            "gol_symbol_key": "domain::Entity",
            "gol_event_symbol_key": "domain::Observation",
            "gol_edge_symbol_key": "domain::Edge",
            "gol_entity_state_symbol_key": "domain::State",
            "gol_embedding_symbol_key": "domain::Embedding",
            "gol_transfer_symbol_key": "domain::Entity",
        },
    )
    handler = AsyncMock()
    VisionCommandProcessor(
        VisionConfig.model_validate(config),
        plugins=PluginRegistry(()),
        handler_factory=lambda _: {"transform": handler},
        ontology_runtime=_admitted_runtime(),
    )


def test_native_routing_executes_with_an_empty_plugin_registry() -> None:
    from galadril_plugins import PluginRegistry

    config = _config()
    config.runtime_tenant_id = "tenant_a"
    data = config.model_dump()
    data["pipeline"] = [
        {
            "step": "classify",
            "type": "route",
            "input_from": ["source"],
            "routing": "regex",
            "branches": {"yes": ["sink"]},
            "params": {
                "field": "text",
                "pattern": "hello",
                "match_branch": "yes",
                "default_branch": "yes",
            },
        },
        {"step": "sink", "type": "sink", "input_from": ["classify"]},
    ]
    config = VisionConfig.model_validate(data)
    command = PipelineCommand(
        admission="test-admission",
        correlation_id=uuid4(),
        pipeline=config.name,
        tenant_id="tenant_a",
        step="classify",
        step_type=StepType.ROUTE,
        resource_class=ResourceClass.CPU,
        payload={
            "text": "hello",
            "record": {"storage_path": "s3://lake/tenant_a/source/object"},
        },
    )
    result = asyncio.run(
        VisionCommandProcessor(
            config,
            plugins=PluginRegistry(()),
            ontology_runtime=_admitted_runtime(),
        ).process(command)
    )
    assert result["branch"] == "yes"


def test_processor_rejects_unconfigured_runtime_adapter() -> None:
    """Fails DBT commands explicitly instead of silently skipping work."""
    command = PipelineCommand(
        payload={
            "record": {
                "storage_path": "s3://lake/" + "default" + "/source/object"
            }
        },
        admission="test-admission",
        correlation_id=uuid4(),
        pipeline="vision",
        step="transform",
        step_type=StepType.DBT,
        resource_class=ResourceClass.CPU,
    )

    with pytest.raises(CommandProcessingError, match="dedicated event-driven"):
        asyncio.run(
            VisionCommandProcessor(
                _config(), ontology_runtime=_admitted_runtime()
            ).process(command)
        )


def test_processor_rejects_pipeline_identity_mismatch() -> None:
    """Prevents a shared actor from executing commands for another pipeline."""
    command = PipelineCommand(
        payload={
            "record": {
                "storage_path": "s3://lake/" + "default" + "/source/object"
            }
        },
        admission="test-admission",
        correlation_id=uuid4(),
        pipeline="other",
        step="transform",
        step_type=StepType.DBT,
        resource_class=ResourceClass.CPU,
    )

    with pytest.raises(CommandProcessingError, match="does not match"):
        asyncio.run(
            VisionCommandProcessor(
                _config(), ontology_runtime=_admitted_runtime()
            ).process(command)
        )


def test_shared_processor_selects_pipeline_by_tenant_and_revision() -> None:
    """One Ray actor can safely execute commands from several tenant DAGs."""
    tenant_a = _config()
    tenant_a.name = "tenant_a/daily/aaaaaaaa"
    tenant_a.runtime_tenant_id = "tenant_a"
    tenant_a.runtime_pipeline_id = "daily"
    tenant_b = _config()
    tenant_b.name = "tenant_b/daily/bbbbbbbb"
    tenant_b.runtime_tenant_id = "tenant_b"
    tenant_b.runtime_pipeline_id = "daily"
    processor = VisionCommandProcessor(
        (tenant_a, tenant_b), ontology_runtime=_admitted_runtime()
    )
    valid = PipelineCommand(
        payload={
            "record": {
                "storage_path": "s3://lake/" + "tenant_b" + "/source/object"
            }
        },
        admission="test-admission",
        correlation_id=uuid4(),
        tenant_id="tenant_b",
        pipeline=tenant_b.name,
        step="transform",
        step_type=StepType.DBT,
        resource_class=ResourceClass.CPU,
    )
    crossed = valid.model_copy(update={"tenant_id": "tenant_a"})

    with pytest.raises(CommandProcessingError, match="dedicated event-driven"):
        asyncio.run(processor.process(valid))
    with pytest.raises(CommandProcessingError, match="tenant or revision"):
        asyncio.run(processor.process(crossed))


def test_processor_sanitizes_failed_gpu_command_without_closing_licorne() -> (
    None
):
    """Vision cleanup preserves LI-ESKG's isolated multi-tenant runtime."""
    config = _config()
    unused_native_module = MagicMock(
        Candidate=object(),
        Observation=object(),
        GeoPoint=object(),
        H3CandidateIndex=object(),
        AsyncResolver=object(),
        ScoreContribution=object(),
        FactorTable=object(),
    )
    identity_runtime = LicorneActorRuntime(
        config.identity_resolution, licorne_module=unused_native_module
    )
    identity_state = IdentityRuntimeState(runtime=identity_runtime)
    adapter = BuiltinStepAdapter(config, identity_state=identity_state)
    processor = VisionCommandProcessor(
        config,
        handler_factory=lambda config: {"transform": adapter},
        ontology_runtime=_admitted_runtime(),
    )
    command = PipelineCommand(
        payload={
            "record": {
                "storage_path": "s3://lake/" + "default" + "/source/object"
            }
        },
        admission="test-admission",
        correlation_id=uuid4(),
        pipeline="vision",
        step="transform",
        step_type=StepType.DBT,
        resource_class=ResourceClass.GPU,
    )
    empty_gpu_cache = MagicMock()
    torch = MagicMock(cuda=MagicMock(empty_cache=empty_gpu_cache))

    async def scenario() -> None:
        structlog.contextvars.bind_contextvars(tenant_id="tenant_a")
        with pytest.raises(
            CommandProcessingError, match="dedicated event-driven"
        ):
            await processor.process(command)
        assert structlog.contextvars.get_contextvars() == {}

    with (
        patch.object(LicorneActorRuntime, "close") as close_identity_runtime,
        patch("galadril_vision.actors.processor.gc.collect") as collect,
        patch.dict(sys.modules, {"torch": torch}),
    ):
        asyncio.run(scenario())

    close_identity_runtime.assert_not_called()
    assert identity_state.runtime is identity_runtime
    collect.assert_called_once_with()
    empty_gpu_cache.assert_called_once_with()


def test_processor_sanitizes_successful_cpu_command() -> None:
    """Runs mandatory cleanup on successful commands without touching CUDA."""
    command = PipelineCommand(
        payload={
            "record": {
                "storage_path": "s3://lake/" + "default" + "/source/object"
            }
        },
        admission="test-admission",
        correlation_id=uuid4(),
        pipeline="vision",
        step="transform",
        step_type=StepType.DBT,
        resource_class=ResourceClass.CPU,
    )
    completed: dict[str, JsonValue] = {"status": "complete"}
    empty_gpu_cache = MagicMock()
    torch = MagicMock(cuda=MagicMock(empty_cache=empty_gpu_cache))

    async def complete(
        received: PipelineCommand, step: PipelineStep
    ) -> dict[str, JsonValue]:
        assert received is command
        assert step.step == command.step
        return completed

    processor = VisionCommandProcessor(
        _config(),
        handler_factory=lambda _config: {
            "transform": MagicMock(execute=complete)
        },
        ontology_runtime=_admitted_runtime(),
    )
    with (
        patch("galadril_vision.actors.processor.gc.collect") as collect,
        patch.dict(sys.modules, {"torch": torch}),
    ):
        result = asyncio.run(processor.process(command))

    assert result == completed
    collect.assert_called_once_with()
    empty_gpu_cache.assert_not_called()


@pytest.mark.parametrize("cleanup", ["cuda", "gc"])
@pytest.mark.parametrize("outcome", ["success", "failure", "cancelled"])
def test_cleanup_failure_preserves_the_handler_outcome(
    outcome: str, cleanup: str
) -> None:
    config = _config()
    handler_failure = CommandProcessingError("handler rejected the command")
    cancellation = asyncio.CancelledError("actor command cancelled")

    async def execute(
        _command: PipelineCommand, _step: PipelineStep
    ) -> dict[str, JsonValue]:
        if outcome == "failure":
            raise handler_failure
        if outcome == "cancelled":
            raise cancellation
        return {"status": "complete"}

    handler = MagicMock(execute=execute)
    processor = VisionCommandProcessor(
        config,
        handler_factory=lambda _config: {"transform": handler},
        ontology_runtime=_admitted_runtime(),
    )
    command = PipelineCommand(
        admission="test-admission",
        correlation_id=uuid4(),
        pipeline="vision",
        step="transform",
        step_type=StepType.DBT,
        resource_class=ResourceClass.GPU,
        payload={"record": {"storage_path": "s3://lake/default/source/object"}},
    )
    cleanup_error = RuntimeError("protected cleanup failure")
    empty_gpu_cache = MagicMock(
        side_effect=cleanup_error if cleanup == "cuda" else None
    )
    collect = MagicMock(
        return_value=0, side_effect=cleanup_error if cleanup == "gc" else None
    )
    torch = MagicMock(cuda=MagicMock(empty_cache=empty_gpu_cache))

    async def scenario() -> None:
        structlog.contextvars.bind_contextvars(tenant_id="default")
        if outcome == "failure":
            with pytest.raises(CommandProcessingError) as fault:
                await processor.process(command)
            assert fault.value is handler_failure
        elif outcome == "cancelled":
            with pytest.raises(asyncio.CancelledError) as fault:
                await processor.process(command)
            assert fault.value is cancellation
        else:
            assert await processor.process(command) == {"status": "complete"}
        assert structlog.contextvars.get_contextvars() == {}

    with (
        patch("galadril_vision.actors.processor.gc.collect", new=collect),
        patch.dict(sys.modules, {"torch": torch}),
        structlog.testing.capture_logs() as events,
    ):
        asyncio.run(scenario())

    collect.assert_called_once_with()
    empty_gpu_cache.assert_called_once_with()
    warning_name = (
        "ray_actor_gpu_cache_cleanup_failed"
        if cleanup == "cuda"
        else "ray_actor_gc_cleanup_failed"
    )
    assert {
        "event": warning_name,
        "error_type": "RuntimeError",
        "log_level": "warning",
    } in events


def test_duplicate_execution_identity_is_rejected_before_factory_calls() -> (
    None
):
    first = _config()
    conflict = first.model_copy(deep=True)
    conflict.runtime_tenant_id = "another_tenant"
    factory = MagicMock(return_value={"transform": MagicMock()})

    with pytest.raises(ValueError, match="execution identities must be unique"):
        VisionCommandProcessor((first, conflict), handler_factory=factory)

    factory.assert_not_called()


def test_invalid_input_capability_prevents_all_route_factory_calls() -> None:
    config = _config()
    invalid = _config()
    invalid.name = "invalid"
    invalid.sources[0].capability_id = "fixture.input.invalid"
    validate_input = MagicMock(
        side_effect=ValueError("Unknown input capability")
    )
    registry = MagicMock(validate_input=validate_input)
    factory = MagicMock(return_value={"transform": MagicMock()})

    with pytest.raises(ValueError, match="Unknown input capability"):
        VisionCommandProcessor(
            (config, invalid), handler_factory=factory, plugins=registry
        )

    validate_input.assert_called_once()
    factory.assert_not_called()


def test_processor_injects_route_handlers_after_admission() -> None:
    execute = AsyncMock(return_value={"backend": "custom"})
    handler = MagicMock(execute=execute)
    factory = MagicMock(return_value={"transform": handler})
    config = _config()
    config.runtime_tenant_id = "tenant_a"
    processor = VisionCommandProcessor(
        config, handler_factory=factory, ontology_runtime=_admitted_runtime()
    )
    command = PipelineCommand(
        payload={
            "record": {
                "storage_path": "s3://lake/" + "tenant_a" + "/source/object"
            }
        },
        admission="test-admission",
        correlation_id=uuid4(),
        tenant_id="tenant_a",
        pipeline="vision",
        step="transform",
        step_type=StepType.DBT,
        resource_class=ResourceClass.CPU,
    )
    assert asyncio.run(processor.process(command)) == {"backend": "custom"}
    with pytest.raises(CommandProcessingError):
        asyncio.run(
            processor.process(
                command.model_copy(update={"tenant_id": "tenant_b"})
            )
        )
    factory.assert_called_once()
    execute.assert_awaited_once()


@pytest.mark.parametrize(
    ("failure_type", "phase", "code"),
    [
        (GolDenied, "runtime_open", "access_denied"),
        (GolDenied, "handler", "access_denied"),
        (GolUnavailable, "runtime_open", "unavailable"),
        (GolUnavailable, "handler", "unavailable"),
    ],
)
def test_processor_preserves_structured_gol_failure(
    failure_type: type[GolDenied] | type[GolUnavailable],
    phase: str,
    code: str,
) -> None:
    """Reports a stable failure category without publishing protected details."""
    execute = AsyncMock()
    open_lease = AsyncMock(wraps=_Gateway().open)
    fault = failure_type("protected detail")
    if phase == "runtime_open":
        open_lease.side_effect = fault
    else:
        execute.side_effect = fault

    handler = MagicMock(execute=execute)
    gateway = MagicMock(open=open_lease)
    processor = VisionCommandProcessor(
        _config(),
        handler_factory=MagicMock(return_value={"transform": handler}),
        ontology_runtime=GolRuntimeManager(gateway),
    )
    command = PipelineCommand(
        payload={"record": {"storage_path": "s3://lake/default/source/object"}},
        admission="test-admission",
        correlation_id=uuid4(),
        pipeline="vision",
        step="transform",
        step_type=StepType.DBT,
        resource_class=ResourceClass.CPU,
    )
    with pytest.raises(CommandProcessingError) as rejected:
        asyncio.run(processor.process(command))

    assert rejected.value.failure.phase == phase
    assert rejected.value.failure.code == code
    assert rejected.value.__cause__ is fault
    assert "protected detail" not in str(rejected.value)


def _resolving_configuration() -> VisionConfig:
    config = _config()
    config.pipeline = [
        PipelineStepConfig.model_validate(
            {
                "step": "resolve",
                "type": "resolve",
                "input_from": ["source"],
            }
        )
    ]
    return config


def _resolve_command(config: VisionConfig) -> PipelineCommand:
    tenant = config.runtime_tenant_id or "default"
    return PipelineCommand(
        payload={
            "record": {
                "record_id": "record",
                "storage_path": f"s3://lake/{tenant}/source/object",
            },
            "data": {"model": "face"},
        },
        admission="test-admission",
        correlation_id=uuid4(),
        tenant_id=tenant,
        pipeline=config.name,
        step="resolve",
        step_type=StepType.RESOLVE,
        resource_class=ResourceClass.CPU,
    )


def test_builtin_resources_are_owned_by_each_route(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = _resolving_configuration()
    first.identity_resolution.enabled = False
    second = first.model_copy(deep=True, update={"name": "second"})
    second.connectors.postgres.database = "second_database"
    second.connectors.s3.bucket = "second_raw"
    factory = BuiltinAdapterFactory()
    snapshots: list[VisionConfig] = []

    def make_handlers(config: VisionConfig) -> Mapping[str, StepHandler]:
        snapshots.append(config)
        return factory(config)

    observed: list[tuple[str, object]] = []

    async def resolve(
        *,
        postgres_config: PostgresConnectorConfig,
        state: object,
        **_kwargs: object,
    ) -> list[list[dict[str, JsonValue]]]:
        observed.append((postgres_config.database, state))
        return [[{"resolved_entity_id": "entity"}]]

    monkeypatch.setattr(builtin, "resolve_entities_batch", resolve)
    processor = VisionCommandProcessor(
        (first, second),
        handler_factory=make_handlers,
        ontology_runtime=_admitted_runtime(),
    )
    first.connectors.postgres.database = "mutated_after_composition"
    second.connectors.s3.bucket = "mutated_after_composition"

    async def run() -> None:
        await processor.process(_resolve_command(first))
        await processor.process(_resolve_command(second))
        await processor.process(_resolve_command(first))

    asyncio.run(run())

    assert [database for database, _ in observed] == [
        "test",
        "second_database",
        "test",
    ]
    assert observed[0][1] is observed[2][1]
    assert observed[0][1] is not observed[1][1]
    assert [snapshot.raw_store.bucket for snapshot in snapshots] == [
        "raw",
        "second_raw",
    ]


def test_same_tenant_routes_share_identity_sequence_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = _resolving_configuration()
    first.runtime_tenant_id = "tenant_a"
    first.identity_resolution.enabled = True
    second = first.model_copy(deep=True, update={"name": "second"})
    resolver_instance = object()
    create_resolver = MagicMock(return_value=resolver_instance)
    observed_resolvers: list[object] = []

    async def resolve(
        *, resolver: object, **_kwargs: object
    ) -> list[list[dict[str, JsonValue]]]:
        observed_resolvers.append(resolver)
        return [[{"resolved_entity_id": "entity"}]]

    monkeypatch.setattr(builtin, "LicorneActorRuntime", create_resolver)
    monkeypatch.setattr(builtin, "resolve_entities_batch", resolve)
    processor = VisionCommandProcessor(
        (first, second), ontology_runtime=_admitted_runtime()
    )

    async def run() -> None:
        await processor.process(_resolve_command(first))
        await processor.process(_resolve_command(second))

    asyncio.run(run())

    create_resolver.assert_called_once_with(first.identity_resolution)
    assert len(observed_resolvers) == 2
    assert all(resolver is resolver_instance for resolver in observed_resolvers)


@pytest.mark.parametrize("conflict", ["identity", "database"])
def test_same_tenant_rejects_conflicting_identity_configuration(
    conflict: str,
) -> None:
    first = _config()
    first.runtime_tenant_id = "tenant_a"
    first.identity_resolution.enabled = True
    second = first.model_copy(deep=True, update={"name": "second"})
    if conflict == "identity":
        second.identity_resolution.candidate_top_k = 16
    else:
        second.connectors.postgres.database = "other_database"
    with pytest.raises(ValueError, match="identity"):
        VisionCommandProcessor(
            (first, second), ontology_runtime=_admitted_runtime()
        )


@pytest.mark.parametrize("linked", [False, True])
def test_plugin_scope_uses_trusted_block_origin_with_root_execution(
    linked: bool,
) -> None:
    config = _config()
    data = config.model_dump()
    data.update(
        runtime_tenant_id="tenant",
        runtime_pipeline_id="root",
        runtime_revision_id="a" * 32,
    )
    step: dict[str, object] = {
        "step": "count",
        "type": "algorithm",
        "input_from": ["source"],
        "capability_id": "fixture.algorithm.count",
    }
    if linked:
        step["origin"] = {
            "pipeline_id": "child",
            "revision_id": "b" * 32,
            "block_id": "count",
        }
    data["pipeline"] = [step]
    config = VisionConfig.model_validate(data)
    scopes: list[PluginScope] = []

    def build_handler(
        scope: PluginScope,
        block: PipelineStep,
        *,
        selected_ids: tuple[str, ...],
    ) -> StepHandler:
        assert block.step == "count"
        assert selected_ids == ("fixture.algorithm.count",)
        scopes.append(scope)
        return MagicMock()

    registry = MagicMock(handler=build_handler)
    VisionCommandProcessor(
        config, plugins=registry, ontology_runtime=_admitted_runtime()
    )
    (scope,) = scopes
    assert scope.tenant_id == "tenant"
    assert scope.pipeline_id == ("child" if linked else "root")
    assert scope.revision_id == ("b" if linked else "a") * 32
    assert scope.execution_id == config.name


def test_processor_rejects_a_plugin_without_a_trusted_tenant() -> None:
    """Rejects an unscoped route before requesting its plugin handler."""
    data = _config().model_dump()
    data["pipeline"] = [
        {
            "step": "count",
            "type": "algorithm",
            "input_from": ["source"],
            "capability_id": "fixture.algorithm.count",
        }
    ]
    config = VisionConfig.model_validate(data)
    build_handler = MagicMock()
    registry = MagicMock(handler=build_handler)
    factory = MagicMock(return_value={"count": MagicMock()})

    with pytest.raises(ValueError, match="require a trusted tenant identity"):
        VisionCommandProcessor(
            config, plugins=registry, handler_factory=factory
        )

    build_handler.assert_not_called()
    factory.assert_not_called()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
