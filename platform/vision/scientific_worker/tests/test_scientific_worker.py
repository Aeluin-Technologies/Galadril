"""Cross-layer checks for pinned scientific execution on a CPU worker."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import AsyncGenerator, Iterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Never
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import httpx
import pytest
import torch
from galadril_inference.common.types import (
    ModelMeta,
    ModelSchema,
    PredictionRequest,
    PredictionResult,
)
from galadril_inference.loading.loader import ArtifactLoader
from galadril_inference.models.base import BaseModel
from galadril_inference.partition.contracts import Report
from galadril_ontology import (
    GolDenied,
    GolEffect,
    GolLease,
    GolRequest,
    active_gol_lease,
)
from galadril_ontology.effect_deadline import (
    EFFECT_COMPLETE_HEADER,
    EFFECT_REQUEST_HEADER,
    RemoteEffect,
)
from galadril_pipeline.config import PipelineStep, RoutingStrategy, StepType
from galadril_pipeline.events import PipelineCommand, ResourceClass
from galadril_scientific_worker import slm_branch
from galadril_scientific_worker.causal_step import CausalStep
from galadril_scientific_worker.profiles import WorkerProfile
from galadril_scientific_worker.worker import (
    NO_MODEL,
    PublishedWorker,
    WorkerBindingError,
)
from galadril_vision.adapters import builtin, inference, partition, routing
from galadril_vision.adapters.builtin import BuiltinStepAdapter
from galadril_vision.adapters.memory import MemorySink
from galadril_vision.application.errors import CommandProcessingError
from galadril_vision.common.config import PipelineStepConfig, VisionConfig
from galadril_vision.compute import tasks
from galadril_vision.compute.tasks import PostgresStores
from galadril_vision.connectors.postgres.client import PostgresClient
from galadril_vision.connectors.postgres.fence import (
    ExecutionFence,
    ExecutionFenceLost,
)
from galadril_vision.connectors.postgres.graph import GraphStore
from galadril_vision.connectors.postgres.vector import (
    IdentityCandidate,
    VectorStore,
)
from galadril_vision.connectors.s3.client import AdmittedObject
from opentelemetry import baggage, context, trace
from pydantic import JsonValue, TypeAdapter

_PROFILE = WorkerProfile(
    tenant_id="tenant_a",
    pipeline_id="text-embedding",
    revision_id="a" * 32,
    step_id="embed",
)
_MODEL_NAME = "vision_worker_cpu_fixture"
_MODEL_VERSION = "1.0.0"
_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


class _FixtureModel(BaseModel):
    loads = 0
    predictions = 0
    unloads = 0

    def __init__(self) -> None:
        self._weights: torch.Tensor | None = None

    def meta(self) -> ModelMeta:
        return ModelMeta(name=_MODEL_NAME, version=_MODEL_VERSION)

    def load(self, artifact_path: str) -> None:
        scale = float(Path(artifact_path).read_text())
        self._weights = torch.tensor([scale, 2 * scale], device="cpu")
        type(self).loads += 1

    def download(self, target_path: str) -> Never:
        raise AssertionError(f"Fixture download requested at {target_path}")

    def predict(self, request: PredictionRequest) -> PredictionResult:
        text = request.features["text"]
        weights = self._weights
        assert isinstance(text, str) and weights is not None
        type(self).predictions += 1
        score = (weights @ torch.tensor([len(text), 1.0], device="cpu")).item()
        assert isinstance(score, float)
        return PredictionResult(
            model_name=_MODEL_NAME,
            model_version=_MODEL_VERSION,
            prediction={"score": score},
            confidence=1.0,
        )

    def input_schema(self) -> ModelSchema:
        return {}

    def output_schema(self) -> ModelSchema:
        return {}

    def cleanup(self) -> None:
        self._weights = None
        type(self).unloads += 1


class _Artifacts(ArtifactLoader):
    def __init__(self, path: Path) -> None:
        self._path = path

    async def exists(self, model_name: str, version: str) -> bool:
        assert (model_name, version) == (_MODEL_NAME, _MODEL_VERSION)
        return True

    async def resolve(self, model_name: str, version: str) -> str:
        assert (model_name, version) == (_MODEL_NAME, _MODEL_VERSION)
        return str(self._path)

    async def upload(
        self, model_name: str, version: str, local_path: str
    ) -> Never:
        raise AssertionError("Fixture model must not publish artifacts")


class _Gateway:
    def __init__(self) -> None:
        self.requests: list[GolRequest] = []
        self.closed = False

    async def open(self, request: GolRequest, admission: str) -> GolLease:
        self.requests.append(request)
        if admission != "accepted":
            raise GolDenied("Test fixture denies the calculation")
        return GolLease(
            tenantId=request.tenant_id,
            ontologyId="test",
            ontologyVersion="1.0.0",
            sourceRevision="revision",
            generationId="generation",
            contextId="context",
        )

    async def resume(self, *_args: object, **_kwargs: object) -> Never:
        raise AssertionError("Workers do not resume broker lineage")

    @asynccontextmanager
    async def protected(
        self,
        request: GolRequest,
        selected: GolLease,
        admission: str,
        *,
        effects: Sequence[GolEffect],
    ) -> AsyncGenerator[tuple[str | None, ...]]:
        del request, selected, admission
        if effects:
            raise AssertionError("Unexpected protected effect")
        yield ()

    def authorized_reads(self, *_args: object, **_kwargs: object) -> Never:
        raise AssertionError("Unexpected protected read")

    async def close(self) -> None:
        self.closed = True


def _config(step_type: StepType = StepType.INFERENCE) -> VisionConfig:
    return VisionConfig.model_validate(
        {
            "name": _PROFILE.execution_id,
            "runtime_tenant_id": _PROFILE.tenant_id,
            "runtime_pipeline_id": _PROFILE.pipeline_id,
            "runtime_revision_id": _PROFILE.revision_id,
            "identity_resolution": {"enabled": False},
            "connectors": {
                "kafka": {
                    "brokers": ["localhost:9092"],
                    "schema_registry": "http://localhost:8081",
                    "consumer_group": "test",
                },
                "s3": {
                    "endpoint": "http://localhost:9000",
                    "region": "us-east-1",
                    "access_key": "test",
                    "secret_key": "test",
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
            "sources": [
                {
                    "id": "source",
                    "topic": "raw",
                    "match_pattern": ".*",
                    "schema_path": "source.avsc",
                }
            ],
            "pipeline": [
                {
                    "step": "embed",
                    "type": step_type.value,
                    "model": _MODEL_NAME
                    if step_type is StepType.INFERENCE
                    else None,
                    "input_from": ["source"],
                },
            ],
        }
    )


def _command(
    *,
    tenant_id: str = _PROFILE.tenant_id,
    execution_id: str = _PROFILE.execution_id,
    admission: str | None = "accepted",
    step_type: StepType = StepType.INFERENCE,
    data: JsonValue = None,
    record_id: str | None = None,
) -> dict[str, JsonValue]:
    command = PipelineCommand(
        correlation_id=uuid4(),
        tenant_id=tenant_id,
        pipeline=execution_id,
        step=_PROFILE.step_id,
        step_type=step_type,
        resource_class=ResourceClass.CPU,
        admission=admission,
        payload={
            "record": {
                **({"record_id": record_id} if record_id is not None else {}),
                "storage_path": "s3://raw/tenant_a/raw/source.txt",
                "raw_payload": {"content": "hello"},
                "gol_value": {},
            },
            "data": data,
        },
    )
    return _JSON_OBJECT.validate_json(command.model_dump_json())


@pytest.fixture
def bound_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[PublishedWorker, _Gateway]]:
    weights = tmp_path / "weights"
    weights.write_text("3", encoding="utf-8")
    cache: dict[inference.EngineKey, inference.EngineEntry] = {}
    monkeypatch.setattr(inference, "_INFERENCE_ENGINES", cache)

    def artifacts(**_options: object) -> _Artifacts:
        return _Artifacts(weights)

    monkeypatch.setattr(inference, "S3Loader", artifacts)
    _FixtureModel.loads = 0
    _FixtureModel.predictions = 0
    _FixtureModel.unloads = 0
    gateway = _Gateway()
    worker = PublishedWorker(
        _PROFILE, _config(), gateway, bindings=frozenset({_MODEL_NAME})
    )
    try:
        yield worker, gateway
    finally:
        worker.drain()


def test_runner_isolates_remote_parents_across_invocations(
    bound_worker: tuple[PublishedWorker, _Gateway],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    worker, gateway = bound_worker
    worker.load(_MODEL_NAME)
    observed: list[tuple[int, str, bool]] = []
    original = gateway.open

    async def observe(request: GolRequest, admission: str) -> GolLease:
        parent = trace.get_current_span().get_span_context()
        observed.append(
            (
                parent.trace_id,
                parent.trace_state.to_header(),
                bool(baggage.get_all()),
            )
        )
        return await original(request, admission)

    monkeypatch.setattr(gateway, "open", observe)
    ambient = trace.set_span_in_context(
        trace.NonRecordingSpan(trace.SpanContext(123, 456, is_remote=False)),
        baggage.set_baggage("private", "ambient"),
    )
    handle = context.attach(ambient)
    first = "00-" + "1" * 32 + "-" + "2" * 16 + "-01"
    second = "00-" + "3" * 32 + "-" + "4" * 16 + "-00"
    carriers: list[JsonValue] = [
        {
            "traceparent": first,
            "tracestate": "vendor=abc",
            "baggage": "private=external",
        },
        None,
        {"traceparent": "malformed"},
        {"traceparent": ["wrong"]},
        "not-a-dictionary",
        {"traceparent": second, "tracestate": "private-invalid-header"},
    ]
    try:
        for index, carrier in enumerate(carriers):
            request = _command(
                admission="rejected" if index == 0 else "accepted"
            )
            if carrier is not None:
                request["trace_context"] = carrier
            before = json.dumps(request)
            outcome = worker.execute("embed", request)
            assert outcome["type"] == ("failed" if index == 0 else "completed")
            assert json.dumps(request) == before
            assert context.get_current() is ambient
    finally:
        context.detach(handle)
    assert observed == [
        (int("1" * 32, 16), "vendor=abc", False),
        *([(0, "", False)] * 4),
        (int("3" * 32, 16), "", False),
    ]
    assert "private-invalid-header" not in caplog.text


def test_cpu_inference_reuses_pinned_weights_and_joins_cleanup(
    bound_worker: tuple[PublishedWorker, _Gateway],
) -> None:
    worker, gateway = bound_worker
    worker.load(_MODEL_NAME)
    worker.load(_MODEL_NAME)

    outputs = [worker.execute("embed", _command()) for _ in range(2)]
    for output in outputs:
        assert output["type"] == "completed"
        payload = output["output"]
        assert isinstance(payload, dict)
        data = payload["data"]
        assert isinstance(data, dict)
        assert data["prediction"] == {"score": 21.0}
    assert _FixtureModel.loads == 1
    assert _FixtureModel.predictions == 2
    assert {request.pipeline_revision_id for request in gateway.requests} == {
        _PROFILE.revision_id
    }

    worker.drain()
    assert _FixtureModel.unloads == 1
    assert gateway.closed
    with pytest.raises(WorkerBindingError):
        worker.execute("embed", _command())


@pytest.mark.parametrize("capability_id", [None, "core.model.entity_embedding"])
def test_profiled_embedding_worker_uses_scribe_without_local_weights(
    capability_id: str | None,
) -> None:
    """Studio publishes the Scribe alias with or without a capability ID."""
    config = _config()
    model = "galadril_scribe.retrieval_models.ProfiledEmbeddings"
    config.pipeline[0] = PipelineStepConfig(
        step="embed",
        type="inference",
        input_from=["source"],
        model=model,
        ontology_required=True,
        capability_id=capability_id,
        params={
            "embedding_space_id": "a" * 64,
            "gol_transfer_symbol_key": "operations::Text",
        },
    )
    gateway = _Gateway()
    worker = PublishedWorker(_PROFILE, config, gateway)
    try:
        worker.load(model)
        with pytest.raises(WorkerBindingError):
            worker.load(_MODEL_NAME)
    finally:
        worker.drain()
    assert gateway.closed


@pytest.mark.parametrize("configured", [True, False])
@pytest.mark.parametrize(
    "model",
    (
        "whisper",
        "siglip",
        "galadril_inference.models.text.glm_ocr.GlmOcrModel",
        "galadril_inference.models.temporal.partition.PartitionTimesFM",
        "galadril_inference.models.statistics.Untrusted",
        "/tmp/external",
        "arbitrary",
        _MODEL_NAME,
    ),
)
def test_broker_blocks_native_selection_before_loading(
    monkeypatch: pytest.MonkeyPatch, model: str, configured: bool
) -> None:
    """Absent and partial broker configuration are equally strict."""
    if configured:
        monkeypatch.setenv("GALADRIL_MODEL_GATEWAY_URL", "")
    config = _config()
    config.pipeline[0].model = model
    config.pipeline[0].ontology_required = True
    config.pipeline[0].params = {"gol_transfer_symbol_key": "test::Sample"}
    with pytest.raises(WorkerBindingError, match="logical"):
        PublishedWorker(_PROFILE, config, _Gateway())
    with pytest.raises(ValueError, match="logical"):
        builtin.BuiltinAdapterFactory()(config)


@pytest.mark.parametrize(
    ("model", "extra"),
    (
        ("eru", {"artifact_path": "/tmp/external"}),
        ("eru", {"params": {"model": "other"}}),
        ("eru", {"params": {"model_class": "custom.Code"}}),
        ("eru", {"params": {"endpoint": "remote"}}),
        ("eru", {"capability_id": "core.model.whisper"}),
        (
            "galadril_inference.models.statistics.RobustLocation",
            {"params": {"partition": {}, "artifact_path": "/tmp/external"}},
        ),
    ),
)
def test_broker_rejects_rebinding_native_exceptions(
    model: str, extra: dict[str, JsonValue]
) -> None:
    """Native exceptions cannot select arbitrary model implementations."""
    config = _config()
    config.pipeline[0] = PipelineStepConfig.model_validate(
        {
            **config.pipeline[0].model_dump(),
            "model": model,
            "ontology_required": True,
            "params": {"gol_transfer_symbol_key": "test::Sample"},
            **extra,
        }
    )
    with pytest.raises(WorkerBindingError):
        PublishedWorker(_PROFILE, config, _Gateway())


@pytest.mark.parametrize(
    "model",
    (
        "eru",
        "galadril_inference.models.text.eru.EruExtractorModel",
        "galadril_inference.models.statistics.RobustLocation",
        "galadril_inference.models.discovery.RobustOutlier",
        "galadril_inference.models.process.ObjectCentricProcess",
    ),
)
def test_broker_preserves_only_fixed_native_calculations_and_eru(
    monkeypatch: pytest.MonkeyPatch, model: str
) -> None:
    """Do not execute weights in this binding test."""
    monkeypatch.setenv("GALADRIL_MODEL_WORKLOAD_KEY_FILE", "/missing")
    config = _config()
    step = config.pipeline[0]
    step.model = model
    step.ontology_required = True
    step.params = {"gol_transfer_symbol_key": "test::Sample"}
    if "eru" not in model:
        step.params.update({"gol_symbol_key": "test::Sample", "partition": {}})
    worker = PublishedWorker(_PROFILE, config, _Gateway())
    worker.drain()


def test_logical_model_survives_publication_without_local_artifact() -> None:
    """A Registry slot requires admission and cannot be rebound to a model path."""
    config = _config()
    config.pipeline[0] = PipelineStepConfig.model_validate(
        {
            "step": "embed",
            "type": "inference",
            "input_from": ["source"],
            "model_requirement": {
                "slot": "entity.embedding",
                "capability": "embedding",
            },
            "ontology_required": True,
            "params": {"gol_transfer_symbol_key": "operations::Text"},
        }
    )
    step = config.to_pipeline_config().pipeline[0]
    assert step.model_requirement is not None
    assert step.model_requirement.slot == "entity.embedding"
    gateway = _Gateway()
    worker = PublishedWorker(_PROFILE, config, gateway)
    try:
        worker.load(NO_MODEL)
        with pytest.raises(WorkerBindingError):
            worker.load(_MODEL_NAME)
        with pytest.raises(WorkerBindingError, match="admission"):
            worker.execute("embed", _command(admission=None))
        result = worker.execute("embed", _command(admission="denied"))
        assert result["type"] == "failed"
        assert len(gateway.requests) == 1
    finally:
        worker.drain()
    assert gateway.closed


def test_worker_rejects_rebinding_and_authorizes_before_prediction(
    bound_worker: tuple[PublishedWorker, _Gateway],
) -> None:
    worker, gateway = bound_worker
    with pytest.raises(WorkerBindingError):
        worker.load("unapproved.module")
    assert _FixtureModel.loads == 0
    worker.load(_MODEL_NAME)

    with pytest.raises(WorkerBindingError):
        worker.execute("other", _command())
    with pytest.raises(WorkerBindingError):
        worker.execute("embed", _command(tenant_id="other"))
    with pytest.raises(WorkerBindingError):
        worker.execute(
            "embed", _command(execution_id="tenant_a/text-embedding/old")
        )
    assert not gateway.requests

    output = worker.execute("embed", _command(admission="denied"))
    assert output["type"] == "failed"
    failure = output["failure"]
    assert isinstance(failure, dict)
    assert failure["code"] == "access_denied"
    assert failure["phase"] == "runtime_open"
    assert len(gateway.requests) == 1
    assert _FixtureModel.predictions == 0


def test_sink_requires_the_controller_fence_before_opening_gateway() -> None:
    gateway = _Gateway()
    worker = PublishedWorker(_PROFILE, _config(StepType.SINK), gateway)
    worker.load(NO_MODEL)
    command = _command(step_type=StepType.SINK)
    try:
        with pytest.raises(ValueError):
            worker.execute("embed", command)
        with pytest.raises(ValueError):
            worker.execute(
                "embed",
                {
                    "command": command,
                    "execution_fence": {"lease_token": str(uuid4()).upper()},
                },
            )
        with pytest.raises(WorkerBindingError, match="Gateway admission"):
            worker.execute(
                "embed",
                {
                    "command": _command(
                        step_type=StepType.SINK, admission=None
                    ),
                    "execution_fence": {"lease_token": str(uuid4())},
                },
            )
        assert not gateway.requests
    finally:
        worker.drain()


def test_sink_uses_only_the_transport_fence_in_the_pinned_gateway_calculation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway = _Gateway()
    worker = PublishedWorker(_PROFILE, _config(StepType.SINK), gateway)
    worker.load(NO_MODEL)
    command = _command(step_type=StepType.SINK, data=[{}])
    event_id = command["event_id"]
    assert isinstance(event_id, str)
    token = uuid4()
    expected = ExecutionFence.for_command(
        tenant_id=_PROFILE.tenant_id,
        pipeline_identity=_PROFILE.execution_id,
        publication_revision=_PROFILE.revision_id,
        step=_PROFILE.step_id,
        command_id=UUID(event_id),
        attempt=0,
        lease_token=token,
        admission="accepted",
    )
    persist_calls = 0

    async def persist(
        *, execution_fence: ExecutionFence | None, **_fields: object
    ) -> list[bool]:
        nonlocal persist_calls
        lease = active_gol_lease()
        assert lease is not None and lease.tenant_id == _PROFILE.tenant_id
        assert execution_fence == expected
        assert trace.get_current_span().get_span_context().trace_id == int(
            "a" * 32, 16
        )
        persist_calls += 1
        if persist_calls == 2:
            raise ExecutionFenceLost()
        return [True]

    monkeypatch.setattr(builtin, "sink_to_db_batch", persist)
    request: dict[str, JsonValue] = {
        "command": command,
        "trace_context": {
            "traceparent": "00-" + "a" * 32 + "-" + "b" * 16 + "-01"
        },
        "execution_fence": {"lease_token": str(token)},
    }
    try:
        completed = worker.execute("embed", request)
        assert completed["type"] == "completed"
        assert len(gateway.requests) == 1
        assert gateway.requests[0].pipeline_revision_id == _PROFILE.revision_id

        failure = worker.execute("embed", request)["failure"]
        assert isinstance(failure, dict)
        assert failure["code"] == "concurrent_conflict"
        assert failure["phase"] == "handler"
    finally:
        worker.drain()


def test_only_the_deployed_embedding_space_reaches_resolution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An untrusted sidecar or data field cannot select an identity space."""
    config = _config(StepType.RESOLVE)
    config.pipeline[0].input_from = ["index"]
    config.pipeline.insert(
        0,
        PipelineStepConfig(
            step="index",
            type="inference",
            input_from=["source"],
            model="galadril_scribe.retrieval_models.ProfiledEmbeddings",
            ontology_required=True,
            params={
                "embedding_space_id": "a" * 64,
                "gol_transfer_symbol_key": "operations::Text",
            },
        ),
    )
    client = PostgresClient(config.postgres)
    vectors = VectorStore(client, config.postgres)
    find = AsyncMock(return_value=[])
    monkeypatch.setattr(VectorStore, "find_resolution_candidates", find)
    monkeypatch.setattr(
        tasks,
        "get_pg_stores",
        AsyncMock(
            return_value=PostgresStores(
                client, vectors, GraphStore(client, config.postgres)
            )
        ),
    )
    worker = PublishedWorker(_PROFILE, config, _Gateway())
    worker.load(NO_MODEL)
    try:
        for digest, record_id, expected in [
            (None, "source", "failed"),
            ("b" * 64, "source", "failed"),
            ("a" * 64, None, "failed"),
            ("a" * 64, "source", "completed"),
        ]:
            data = _JSON_OBJECT.validate_python(
                {
                    "prediction": {
                        "embedding": [1.0] + [0.0] * 1023,
                        "modality": "text",
                    },
                    "model_name": "fixture/index",
                    "model_version": "v1",
                }
            )
            if digest:
                data.update(
                    {
                        "embedding_profile": digest,
                        "embedding_execution_id": "c" * 64,
                        "embedding_artifact_sha256": "d" * 64,
                    }
                )
            result = worker.execute(
                "embed",
                _command(
                    step_type=StepType.RESOLVE, data=data, record_id=record_id
                ),
            )
            assert result["type"] == expected
            if expected == "completed":
                output = result["output"]
                assert isinstance(output, dict)
                entities = output["data"]
                assert isinstance(entities, list)
                (entity,) = entities
                assert isinstance(entity, dict)
                assert entity["resolution_action"] == "index_source"
                assert entity["embedding_profile"] == digest
        find.assert_not_awaited()
    finally:
        worker.drain()


def test_native_routes_share_only_compatible_identity_owners(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A lost fence blocks resolution even when the actor already owns a runtime."""
    factory = builtin.BuiltinAdapterFactory()
    config = _config(StepType.RESOLVE)
    config.identity_resolution = config.identity_resolution.model_copy(
        update={"enabled": True}
    )
    (step,) = config.to_pipeline_config().pipeline
    command = PipelineCommand.model_validate(
        _command(step_type=StepType.RESOLVE, data={"prediction": {}})
    )
    fence = ExecutionFence.for_command(
        tenant_id=_PROFILE.tenant_id,
        pipeline_identity=_PROFILE.execution_id,
        publication_revision=_PROFILE.revision_id,
        step=_PROFILE.step_id,
        command_id=command.event_id,
        attempt=0,
        lease_token=uuid4(),
        admission="accepted",
    )
    client = PostgresClient(config.postgres)
    stores = PostgresStores(
        client,
        VectorStore(client, config.postgres),
        GraphStore(client, config.postgres),
    )
    monkeypatch.setattr(
        builtin, "get_pg_stores", AsyncMock(return_value=stores)
    )
    acquire = AsyncMock(side_effect=ExecutionFenceLost())
    monkeypatch.setattr(VectorStore, "run_identity_work", acquire)
    for _ in range(2):
        adapter = factory(config)[step.step]
        assert isinstance(adapter, BuiltinStepAdapter)
        with pytest.raises(ExecutionFenceLost):
            asyncio.run(adapter.execute(command, step, execution_fence=fence))
    assert acquire.await_count == 2
    incompatible = config.model_copy(deep=True)
    incompatible.identity_resolution = config.identity_resolution.model_copy(
        update={
            "candidate_top_k": config.identity_resolution.candidate_top_k + 1
        }
    )
    with pytest.raises(ValueError, match="resolver bindings"):
        factory(incompatible)


def test_identity_disabled_resolution_uses_scoped_read_only_candidate_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config(StepType.RESOLVE)
    gateway = _Gateway()
    client = PostgresClient(config.postgres)
    vectors = VectorStore(client, config.postgres)
    graph = GraphStore(client, config.postgres)
    lookups: list[str] = []

    async def find(
        _store: VectorStore,
        *,
        embedding: list[float],
        modality: str,
        tenant_id: str,
        top_k: int,
    ) -> list[IdentityCandidate]:
        lease = active_gol_lease()
        assert lease is not None and lease.tenant_id == tenant_id
        assert len(embedding) == 1024
        assert modality == "text"
        assert top_k == config.identity_resolution.candidate_top_k
        lookups.append(tenant_id)
        return [IdentityCandidate("existing-entity", 0.99, modality)]

    monkeypatch.setattr(VectorStore, "find_resolution_candidates", find)
    monkeypatch.setattr(
        tasks,
        "get_pg_stores",
        AsyncMock(return_value=PostgresStores(client, vectors, graph)),
    )
    worker = PublishedWorker(_PROFILE, config, gateway)
    worker.load(NO_MODEL)
    try:
        result = worker.execute(
            "embed",
            _command(
                step_type=StepType.RESOLVE,
                data=_JSON_OBJECT.validate_python(
                    {
                        "model_name": "text",
                        "prediction": {"embedding": [0.1] * 1024},
                    }
                ),
            ),
        )
        output = result["output"]
        assert isinstance(output, dict)
        resolved = output["data"]
        assert isinstance(resolved, list)
        (entity,) = resolved
        assert isinstance(entity, dict)
        assert entity["resolved_entity_id"] == "existing-entity"
        assert entity["resolution_action"] == "assign_legacy"
        assert lookups == [_PROFILE.tenant_id]
        assert len(gateway.requests) == 1
    finally:
        worker.drain()


@pytest.mark.parametrize("kind", [StepType.CAUSAL, StepType.RESOLVE])
def test_stateful_science_requires_a_matching_controller_fence(
    monkeypatch: pytest.MonkeyPatch, kind: StepType
) -> None:
    config = _config(kind)
    if kind is StepType.RESOLVE:
        config.identity_resolution = config.identity_resolution.model_copy(
            update={"enabled": True}
        )
    gateway = _Gateway()
    worker = PublishedWorker(_PROFILE, config, gateway)
    worker.load(NO_MODEL)
    command = _command(step_type=kind)
    event_id = command["event_id"]
    assert isinstance(event_id, str)
    token = uuid4()
    expected = ExecutionFence.for_command(
        tenant_id=_PROFILE.tenant_id,
        pipeline_identity=_PROFILE.execution_id,
        publication_revision=_PROFILE.revision_id,
        step=_PROFILE.step_id,
        command_id=UUID(event_id),
        attempt=0,
        lease_token=token,
        admission="accepted",
    )

    async def execute(
        _adapter: BuiltinStepAdapter | CausalStep,
        scoped: PipelineCommand,
        step: PipelineStep,
        *,
        execution_fence: ExecutionFence,
    ) -> dict[str, JsonValue]:
        assert step.type is kind
        assert scoped.event_id == UUID(event_id)
        assert execution_fence == expected
        lease = active_gol_lease()
        assert lease is not None and lease.tenant_id == _PROFILE.tenant_id
        return {"data": {"applied": True}}

    adapter = CausalStep if kind is StepType.CAUSAL else BuiltinStepAdapter
    monkeypatch.setattr(adapter, "execute", execute)
    try:
        with pytest.raises(ValueError):
            worker.execute("embed", command)
        with pytest.raises(WorkerBindingError, match="Gateway admission"):
            worker.execute(
                "embed",
                {
                    "command": {**command, "admission": None},
                    "execution_fence": {"lease_token": str(token)},
                },
            )
        assert not gateway.requests

        completed = worker.execute(
            "embed",
            {
                "command": command,
                "execution_fence": {"lease_token": str(token)},
            },
        )
        assert completed == {
            "type": "completed",
            "output": {"data": {"applied": True}},
        }
        assert len(gateway.requests) == 1
        assert gateway.requests[0].pipeline_revision_id == _PROFILE.revision_id
    finally:
        worker.drain()


_ROUTE_PATTERN = (
    r"(?<=dossier\s+)(?P<case_id>[A-Z]+)-(?P=case_id)(?:/(?P<section>\d+))?"
)


def _route_config(
    strategy: RoutingStrategy = RoutingStrategy.REGEX,
) -> VisionConfig:
    config = _config()
    params = {
        "pattern": _ROUTE_PATTERN,
        "match_branch": "legal",
        "default_branch": "archive",
        "timeout_seconds": 0.01,
        "max_characters": 256,
    }
    config.pipeline = [
        PipelineStepConfig.model_validate(
            {
                "step": _PROFILE.step_id,
                "type": "route",
                "routing": strategy.value,
                "input_from": ["source"],
                "branches": {
                    "legal": ["legal-next"],
                    "archive": ["archive-next"],
                },
                "params": params,
            }
        ),
        PipelineStepConfig(
            step="legal-next",
            type=StepType.FORWARD,
            input_from=[_PROFILE.step_id],
        ),
        PipelineStepConfig(
            step="archive-next",
            type=StepType.FORWARD,
            input_from=[_PROFILE.step_id],
        ),
    ]
    return config


def _route_command(text: JsonValue) -> dict[str, JsonValue]:
    command = _command(step_type=StepType.ROUTE)
    payload = command["payload"]
    assert isinstance(payload, dict)
    record = payload["record"]
    assert isinstance(record, dict)
    record["raw_payload"] = {"content": text}
    payload["branch"] = "caller-selected"
    payload["successors"] = ["caller-selected"]
    return command


def test_regex_worker_returns_only_the_proposed_full_grammar_decision() -> None:
    gateway = _Gateway()
    worker = PublishedWorker(_PROFILE, _route_config(), gateway)
    worker.load(NO_MODEL)
    try:
        assert worker.execute("embed", _route_command("dossier  REQ-REQ")) == {
            "type": "completed",
            "output": {
                "branch": "legal",
                "extractions": {"case_id": "REQ", "section": None},
            },
        }
        assert worker.execute("embed", _route_command("dossier  REQ-ABC")) == {
            "type": "completed",
            "output": {"branch": "archive", "extractions": {}},
        }
        assert len(gateway.requests) == 2
        assert {request.block_id for request in gateway.requests} == {
            _PROFILE.step_id
        }

        for invalid in (7, "x" * 257):
            failure = worker.execute("embed", _route_command(invalid))
            assert failure["type"] == "failed"
            assert "output" not in failure
    finally:
        worker.drain()


def test_regex_worker_keeps_native_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[float] = []

    class TimedPattern:
        groups = 0

        def search(self, subject: str, *, timeout: float) -> None:
            assert subject == "text"
            seen.append(timeout)
            raise TimeoutError("fixture timeout")

    def compile_pattern(pattern: str) -> TimedPattern:
        assert pattern == _ROUTE_PATTERN
        return TimedPattern()

    monkeypatch.setattr(routing.regex, "compile", compile_pattern)
    worker = PublishedWorker(_PROFILE, _route_config(), _Gateway())
    worker.load(NO_MODEL)
    try:
        failed = worker.execute("embed", _route_command("text"))
        assert failed["type"] == "failed"
        assert "output" not in failed
        assert seen == [0.01]
    finally:
        worker.drain()


def test_worker_rejects_metadata_router_profiles() -> None:
    with pytest.raises(WorkerBindingError):
        PublishedWorker(
            _PROFILE, _route_config(RoutingStrategy.METADATA), _Gateway()
        )


_ROUTING_TRANSFER = "vision.routing::RouteText"


class _RoutingGateway(_Gateway):
    def __init__(self) -> None:
        super().__init__()
        self.transfer_allowed = True
        self.transferring = False
        self.exits: list[bool | None] = []

    async def open(self, request: GolRequest, admission: str) -> GolLease:
        lease = await super().open(request, admission)
        return GolLease.model_validate(
            {
                **lease.model_dump(by_alias=True),
                "contextId": lease.context_id,
                "symbols": [
                    {
                        "key": _ROUTING_TRANSFER,
                        "name": "RouteText",
                        "kind": "struct",
                        "version": "1.0.0",
                    }
                ],
            }
        )

    @asynccontextmanager
    async def protected(
        self,
        request: GolRequest,
        selected: GolLease,
        admission: str,
        *,
        effects: Sequence[GolEffect],
        remote_effect: RemoteEffect | None = None,
    ) -> AsyncGenerator[tuple[str | None, ...]]:
        assert request.tenant_id == _PROFILE.tenant_id
        assert selected.context_id == "context"
        assert admission == "accepted"
        assert [
            (
                effect.operation,
                effect.target,
                effect.destination,
                effect.purpose,
            )
            for effect in effects
        ] == [("transfer", _ROUTING_TRANSFER, "llm", "classification")]
        if not self.transfer_allowed:
            raise GolDenied("Test fixture denies the transfer")
        self.transferring = True
        completed = False
        try:
            yield (None,)
            completed = True
        finally:
            self.transferring = False
            self.exits.append(
                None
                if remote_effect is not None and remote_effect.pending
                else completed
            )

    protected_remote = protected


def test_published_hipporag_uses_the_fenced_evidence_adapter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config(StepType.SINK)
    config.pipeline = [
        PipelineStepConfig.model_validate(
            {
                **config.pipeline[0].model_dump(),
                "capability_id": "core.output.hipporag2",
                "capability_version": "1.0.0",
                "params": {
                    "gol_transfer_symbol_key": _ROUTING_TRANSFER,
                    "gol_derived_symbol_key": _ROUTING_TRANSFER,
                },
            }
        )
    ]
    gateway = _RoutingGateway()
    worker = PublishedWorker(_PROFILE, config, gateway)
    worker.load(NO_MODEL)
    command = _command(step_type=StepType.SINK)
    token = uuid4()
    called = False

    async def index(
        _adapter: MemorySink,
        scoped: PipelineCommand,
        step: PipelineStep,
        *,
        execution_fence: ExecutionFence,
    ) -> dict[str, JsonValue]:
        nonlocal called
        assert step.capability_id == "core.output.hipporag2"
        assert execution_fence == ExecutionFence.for_command(
            tenant_id=_PROFILE.tenant_id,
            pipeline_identity=_PROFILE.execution_id,
            publication_revision=_PROFILE.revision_id,
            step=_PROFILE.step_id,
            command_id=scoped.event_id,
            attempt=scoped.attempt,
            lease_token=token,
            admission="accepted",
        )
        lease = active_gol_lease()
        assert lease is not None and lease.symbol(_ROUTING_TRANSFER) is not None
        called = True
        return {"indexed_units": 2}

    monkeypatch.setattr(MemorySink, "execute", index)
    try:
        with pytest.raises(ValueError):
            worker.execute("embed", command)
        assert not gateway.requests and not called

        assert worker.execute(
            "embed",
            {
                "command": command,
                "execution_fence": {"lease_token": str(token)},
            },
        ) == {"type": "completed", "output": {"indexed_units": 2}}
        assert called
    finally:
        worker.drain()


def _slm_config() -> VisionConfig:
    config = _route_config(RoutingStrategy.SLM)
    config.pipeline[0] = PipelineStepConfig.model_validate(
        {
            **config.pipeline[0].model_dump(),
            "model": "classifier",
            "params": {
                "gol_transfer_symbol_key": _ROUTING_TRANSFER,
                "instructions": "Classify the two fixture labels",
                "metadata_fields": ["record.gol_value"],
                "fallback_models": ["classifier_backup"],
                "reasoning_effort": "minimal",
                "timeout_seconds": 60,
            },
        }
    )
    return config


def test_slm_worker_holds_transfer_until_scribe_returns_a_proposal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway = _RoutingGateway()
    observed: list[httpx.Request] = []
    branch = "legal"

    def classify(request: httpx.Request) -> httpx.Response:
        assert gateway.transferring
        observed.append(request)
        return httpx.Response(
            200,
            headers={
                EFFECT_COMPLETE_HEADER: request.headers[EFFECT_REQUEST_HEADER]
            },
            json={
                "branch": branch,
                "model_alias": "classifier_backup",
                "fallback": True,
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(classify))

    def build_client(**_: object) -> httpx.AsyncClient:
        return client

    monkeypatch.setattr(routing.httpx, "AsyncClient", build_client)
    worker = PublishedWorker(_PROFILE, _slm_config(), gateway)
    worker.load(NO_MODEL)
    try:
        assert worker.execute("embed", _route_command("dossier")) == {
            "type": "completed",
            "output": {
                "branch": "legal",
                "routing_model": "classifier_backup",
                "routing_fallback": True,
            },
        }
        (request,) = observed
        assert request.url == httpx.URL("http://127.0.0.1:8092/pipeline/route")
        assert request.headers.get("x-galadril-effect-deadline")
        body = _JSON_OBJECT.validate_json(request.content)
        assert _JSON_OBJECT.validate_json(str(body["text"])) == {
            "content": "dossier",
            "metadata": {"record.gol_value": {}},
        }
        assert body["labels"] == ["legal", "archive"]
        assert body["model_alias"] == "classifier"
        assert body["fallback_models"] == ["classifier_backup"]
        assert body["reasoning_effort"] == "minimal"
        budget = body["timeout_seconds"]
        assert isinstance(budget, float)
        assert 0 < budget <= 20
        assert gateway.exits == [True]

        branch = "undeclared"
        assert (
            worker.execute("embed", _route_command("undeclared"))["type"]
            == "failed"
        )
        assert gateway.exits == [True, False]

        gateway.transfer_allowed = False
        assert (
            worker.execute("embed", _route_command("denied"))["type"]
            == "failed"
        )
        assert len(observed) == 2
    finally:
        worker.drain()
    assert client.is_closed


def test_slm_worker_expires_stalled_scribe_without_a_successful_transfer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway = _RoutingGateway()

    async def stalled(_: httpx.Request) -> httpx.Response:
        assert gateway.transferring
        await asyncio.sleep(10)
        raise AssertionError(
            "The route must stop within its live transfer window"
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(stalled))

    def build_client(**_: object) -> httpx.AsyncClient:
        return client

    monkeypatch.setattr(routing.httpx, "AsyncClient", build_client)
    monkeypatch.setattr(routing, "_SCRIBE_TRANSPORT_MARGIN_SECONDS", 0.01)
    monkeypatch.setattr(slm_branch, "EFFECT_WINDOW_SECONDS", 0.05)
    worker = PublishedWorker(_PROFILE, _slm_config(), gateway)
    worker.load(NO_MODEL)
    try:
        failed = worker.execute("embed", _route_command("dossier"))
        assert failed["type"] == "failed"
        assert _JSON_OBJECT.validate_python(failed["failure"])["code"] == (
            "deadline_exceeded"
        )
        assert gateway.exits == [None]
        assert not gateway.transferring
    finally:
        worker.drain()


def _algorithm_config(
    capability: str = "utils.algorithm.email", version: str | None = "1.0.0"
) -> VisionConfig:
    config = _config()
    config.pipeline = [
        PipelineStepConfig.model_validate(
            {
                "step": _PROFILE.step_id,
                "type": "algorithm",
                "input_from": ["source"],
                "capability_id": capability,
                "capability_version": version,
            }
        )
    ]
    return config


# Mail participant and dossier normalization stay covered by the plugin suites.
# Even an installed, correctly-versioned algorithm must never open in this worker.
@pytest.mark.parametrize(
    ("capability", "version"),
    [
        ("utils.algorithm.email", "1.0.0"),
        ("law.algorithm.dossier", "0.3.0"),
        ("signalprobe.algorithm.count", "7.2.1"),
    ],
)
def test_installed_algorithm_needs_an_isolated_runtime(
    capability: str, version: str
) -> None:
    gateway = _Gateway()
    with pytest.raises(WorkerBindingError, match="isolated plugin runtime"):
        PublishedWorker(
            _PROFILE, _algorithm_config(capability, version), gateway
        )
    assert gateway.requests == []


@pytest.mark.parametrize(
    ("allowlist", "capability", "version"),
    [
        ("law", "utils.algorithm.email", "1.0.0"),
        ("utils", "utils.algorithm.email", "2.0.0"),
        ("utils", "utils.algorithm.email", None),
        ("utils", "utils.algorithm.email_context", "1.0.0"),
    ],
)
def test_algorithm_cannot_bypass_deployment_capability_selection(
    monkeypatch: pytest.MonkeyPatch,
    allowlist: str,
    capability: str,
    version: str | None,
) -> None:
    monkeypatch.setenv("GALADRIL_PLUGIN_ALLOWLIST", allowlist)
    gateway = _Gateway()
    with pytest.raises(WorkerBindingError, match="isolated plugin runtime"):
        PublishedWorker(
            _PROFILE, _algorithm_config(capability, version), gateway
        )
    assert gateway.requests == []


class _PartitionGateway(_Gateway):
    async def open(self, request: GolRequest, admission: str) -> GolLease:
        lease = await super().open(request, admission)
        fields = {
            "lat": {"type": "number"},
            "lon": {"type": "number"},
            "value": {"type": "number"},
        }
        reference = {
            "type": "object",
            "properties": {
                "type": {"const": "test::Group@1.0.0"},
                "id": {"type": "string"},
            },
            "required": ["type", "id"],
            "additionalProperties": False,
        }
        return GolLease.model_validate(
            {
                **lease.model_dump(),
                "context_id": "private",
                "symbols": [
                    {
                        "name": "Sample",
                        "key": "test::Sample",
                        "kind": "struct",
                        "version": "1.0.0",
                        "properties": {
                            **fields,
                            "groups": {"type": "List<Ref<test::Group>>"},
                            "tick": {"type": "I32"},
                        },
                    }
                ],
                "schemas": {
                    "test::Sample": {
                        "type": "object",
                        "properties": {
                            **fields,
                            "groups": {"type": "array", "items": reference},
                            "tick": {"type": "string", "pattern": "^[0-9]+$"},
                        },
                        "required": list(fields),
                        "additionalProperties": False,
                    }
                },
            }
        )


@pytest.mark.parametrize(
    "confirmation",
    [
        "matching",
        "missing",
        "foreign",
        "oversize",
        "untrusted",
        "tenant",
        "slot",
        "missing_receipt",
        "oversized_receipt",
        "duplicate_receipt",
    ],
)
def test_eru_bridge_holds_the_admitted_transfer(
    monkeypatch: pytest.MonkeyPatch, confirmation: str
) -> None:
    """One bounded Scribe call must settle inside GOL, without loading GLiNER."""
    config = _config()
    step = config.pipeline[0]
    model = "galadril_inference.models.text.eru.EruExtractorModel"
    step.model = model
    step.ontology_required = True
    step.params = {"gol_transfer_symbol_key": "test::Sample"}
    if confirmation == "untrusted":
        config.connectors.scribe_endpoint = "https://other.invalid"
    events: list[str] = []

    class Gateway(_PartitionGateway):
        @asynccontextmanager
        async def protected_remote(
            self,
            request: GolRequest,
            selected: GolLease,
            admission: str,
            *,
            effects: Sequence[GolEffect],
            remote_effect: RemoteEffect,
        ) -> AsyncGenerator[tuple[str | None, ...]]:
            (effect,) = effects
            assert effect.operation == "transfer"
            assert effect.destination == "llm"
            assert effect.target == "test::Sample"
            assert effect.purpose == "extraction"
            events.append("permit")
            try:
                yield (None,)
            finally:
                events.append(
                    "complete" if remote_effect.settled else "pending"
                )

    async def forbidden(*args: object, **kwargs: object) -> Never:
        pytest.fail("Eru must never prepare a local inference engine")

    def dispatch(request: httpx.Request) -> httpx.Response:
        assert events == ["permit"]
        assert str(request.url) == "http://127.0.0.1:8092/pipeline/generate"
        assert request.headers["x-galadril-model-tenant"] == _PROFILE.tenant_id
        assert request.headers["x-galadril-effect-deadline"].isdecimal()
        assert b"hello" in request.content
        proof = request.headers[EFFECT_REQUEST_HEADER]
        events.append("request")
        headers: dict[str, str] = (
            {}
            if confirmation == "missing"
            else {
                EFFECT_COMPLETE_HEADER: "0" * 32
                if confirmation == "foreign"
                else proof
            }
        )
        if confirmation != "missing_receipt":
            headers["x-galadril-model-execution"] = json.dumps(
                {
                    "tenant": "forged"
                    if confirmation == "tenant"
                    else _PROFILE.tenant_id,
                    "slot": "other"
                    if confirmation == "slot"
                    else "scribe.generation",
                    "capability": "generation",
                    "origin": "tenant_binding",
                    "profile_revision": "b" * 32,
                    "execution_id": str(uuid4()),
                    "deployment": "hosted",
                    "model": "managed",
                    "revision": "v1",
                    "provider": "ray",
                    "adapter": "llama-gguf",
                    "contract_sha256": "a" * 64,
                    "remote_weights_unverified": False,
                }
            )
        receipt_header = "x-galadril-model-execution"
        if confirmation == "oversized_receipt":
            headers[receipt_header] += " " * 2048
        if confirmation == "oversize":
            return httpx.Response(200, headers=headers, content=b"x" * 1048577)
        fields = list(headers.items())
        if confirmation == "duplicate_receipt":
            fields.append((receipt_header, headers[receipt_header]))
        return httpx.Response(
            200, headers=fields, json={"entities": [], "relations": []}
        )

    client = httpx.AsyncClient

    def transport(**kwargs: object) -> httpx.AsyncClient:
        assert kwargs["trust_env"] is False
        assert kwargs["follow_redirects"] is False
        return client(transport=httpx.MockTransport(dispatch))

    monkeypatch.setattr(
        BuiltinStepAdapter, "prepare_inference_model", forbidden
    )
    monkeypatch.setattr(httpx, "AsyncClient", transport)
    worker = PublishedWorker(_PROFILE, config, Gateway())
    try:
        worker.load(model)
        assert (
            worker.execute("embed", _command(admission="denied"))["type"]
            == "failed"
        )
        assert not events
        result = worker.execute("embed", _command())
        if confirmation == "matching":
            assert result["type"] == "completed"
            output = _JSON_OBJECT.validate_python(result["output"])
            data = _JSON_OBJECT.validate_python(output["data"])
            assert data["model_name"] == "managed"
            assert data["model_version"] == "v1"
            receipt = _JSON_OBJECT.validate_python(data["model_execution"])
            assert receipt["tenant"] == _PROFILE.tenant_id
            assert data["prediction"] == {"entities": [], "relations": []}
            assert events == ["permit", "request", "complete"]
        else:
            assert result["type"] == "failed"
            if confirmation == "untrusted":
                assert not events
            elif confirmation in {
                "tenant",
                "slot",
                "missing_receipt",
                "oversized_receipt",
                "duplicate_receipt",
            }:
                assert events == ["permit", "request", "complete"]
            else:
                assert events == ["permit", "request", "pending"]
    finally:
        worker.drain()


def _check_partition_sink(
    config: VisionConfig,
    output: dict[str, JsonValue],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config.pipeline.append(
        PipelineStepConfig(
            step="store",
            type="sink",
            input_from=["embed"],
            ontology_required=True,
            params={
                "gol_event_symbol_key": "test::Sample",
                "gol_transfer_symbol_key": "test::Sample",
                "gol_symbol_key": "test::Sample",
            },
        )
    )
    profile = _PROFILE.model_copy(update={"step_id": "store"})
    sink = PublishedWorker(profile, config, _PartitionGateway())
    writes: list[dict[str, object]] = []

    async def persist(**params: object) -> list[bool]:
        writes.append(params)
        return [True]

    monkeypatch.setattr(builtin, "sink_to_db_batch", persist)
    command = _command(step_type=StepType.SINK)
    command.update(step="store", payload=output)
    invocation: dict[str, JsonValue] = {
        "command": command,
        "execution_fence": {"lease_token": str(uuid4())},
    }
    try:
        sink.load(NO_MODEL)
        result = sink.execute("store", invocation)
        assert result["type"] == "completed", result
        (params,) = writes
        assert params["event_only"] is True
        assert params["resolved_items"] == [[]]
        assert isinstance(params["execution_fence"], ExecutionFence)
        record = _JSON_OBJECT.validate_python(output["record"])
        event = _JSON_OBJECT.validate_python(record["gol_value"])
        command["payload"] = {
            **output,
            "record": {**record, "record_id": "0" * 64},
        }
        assert sink.execute("store", invocation)["type"] == "failed"
        encoded = event["partition_report"]
        assert isinstance(encoded, str)
        missing = _JSON_OBJECT.validate_json(encoded)
        missing.pop("run_id")
        command["payload"] = {
            "record": {
                **record,
                "gol_value": {**event, "partition_report": json.dumps(missing)},
            },
            "data": {"prediction": {"partition": missing}},
        }
        assert sink.execute("store", invocation)["type"] == "failed"
        for bad in (
            None,
            {**event, "step_id": "other"},
            {**event, "partition_report": "{}"},
        ):
            command["payload"] = {
                **output,
                "record": {**record, "gol_value": bad},
            }
            assert sink.execute("store", invocation)["type"] == "failed"
        command["payload"] = {
            **output,
            "data": {"prediction": {"partition": {"pipeline": "other"}}},
        }
        assert sink.execute("store", invocation)["type"] == "failed"
        assert len(writes) == 1
    finally:
        sink.drain()


@pytest.mark.parametrize("scheduled", [False, True])
def test_published_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scheduled: bool
) -> None:
    """A signed observation and its follow-up decision use one evaluated cut."""
    from galadril_inference.storage.local import LocalLoader

    def artifacts(**_options: object) -> LocalLoader:
        return LocalLoader(tmp_path)

    monkeypatch.setattr(inference, "S3Loader", artifacts)
    monkeypatch.setattr(inference, "_INFERENCE_ENGINES", {})
    config = _config()
    model = "galadril_inference.models.discovery.RobustOutlier"
    config.pipeline[0] = PipelineStepConfig(
        step="embed",
        type="inference",
        input_from=["source"],
        model=model,
        ontology_required=True,
        params={
            "gol_symbol_key": "test::Sample",
            "gol_transfer_symbol_key": "test::Sample",
            "investigate": True,
            **({"trigger": "cron", "cron": "0 * * * *"} if scheduled else {}),
            "partition": {
                "version": "1.0.0",
                "features": ["value"],
                "axes": [{"kind": "category", "field": "tick"}],
                "discovery": {"series": "pressure"},
            },
        },
    )
    control: dict[str, JsonValue] = {
        "prior": None,
        "overrides": {},
        "request_id": None,
    }

    class Reader(_PartitionGateway):
        async def partition_read(
            self,
            request: GolRequest,
            selected: GolLease,
            admission: str,
            operation: str,
        ) -> dict[str, JsonValue]:
            assert active_gol_lease() is selected
            assert (request.block_id, admission, operation) == (
                "embed",
                "accepted",
                "scope",
            )
            return control

    worker = PublishedWorker(_PROFILE, config, Reader())
    try:
        worker.load(model)
        command = _command(record_id="observation")
        payload = command["payload"]
        assert isinstance(payload, dict)
        record = payload["record"]
        assert isinstance(record, dict)
        output: dict[str, JsonValue] = {}
        clock = "2026-01-01T00:00:00+00:00"
        if scheduled:
            command["occurred_at"] = clock
            payload.pop("data")
            payload["scheduled_for"] = clock
            record.clear()
            record.update(
                tenant_id=_PROFILE.tenant_id,
                storage_path="s3://raw/tenant_a/raw/source.txt",
            )
        for last in (8, 100):
            rows = [
                {"lat": 4, "lon": 0, "tick": "1", "value": v}
                for v in [1, 2, 3, 4, 5, 6, 7, last]
            ]
            control["rows"] = _JSON_OBJECT.validate_json(
                json.dumps({"input": rows})
            )["input"]
            if not scheduled:
                record["raw_payload"] = {"content": "untrusted inline content"}
            result = worker.execute("embed", command)
            assert result["type"] == "completed", result
            output = _JSON_OBJECT.validate_python(result["output"])
            stored = _JSON_OBJECT.validate_python(output["record"])
            event = _JSON_OBJECT.validate_python(stored["gol_value"])
            encoded = event["partition_report"]
            assert isinstance(encoded, str)
            report = _JSON_OBJECT.validate_json(encoded)
            discovery = _JSON_OBJECT.validate_python(report["discovery"])
            assert discovery["series"] == "pressure"
            findings = discovery["findings"]
            assert isinstance(findings, list) and findings
            first = _JSON_OBJECT.validate_python(findings[0])
            assert first["kind"] == "score"
            assert first["active"] is (last == 100)
            assert report["run_id"] == stored["record_id"]
            assert report["investigate"] is True
            assert (
                "raw_payload" not in discovery and "raw_payload" not in stored
            )
            if scheduled:
                assert stored["timestamp"] == clock
                assert report["observed_ms"] == 1767225600000
        proposal = Report.model_validate(
            {k: report[k] for k in Report.model_fields if k in report}
        )
        assert proposal.discovery
        wrong_series = proposal.discovery.model_copy(update={"series": "other"})
        with monkeypatch.context() as patches:
            for replacement in (None, wrong_series):
                forged = proposal.model_copy(update={"discovery": replacement})
                reply = PredictionResult(
                    proposal.model,
                    proposal.version,
                    {"partition": forged.model_dump(mode="json")},
                )
                predictor = AsyncMock(return_value=reply)
                patches.setattr(partition, "predict_with_admission", predictor)
                assert worker.execute("embed", command)["type"] == "failed"
                predictor.assert_awaited_once()
        if scheduled:
            for value in (None, "2026-01-02T00:00:00Z", "2026-01-01T00:00:00"):
                payload["scheduled_for"] = value
                assert worker.execute("embed", command)["type"] == "failed"
        else:
            payload["scheduled_for"] = command["occurred_at"]
            assert worker.execute("embed", command)["type"] == "failed"
    finally:
        worker.drain()
    _check_partition_sink(config, output, monkeypatch)


@pytest.mark.parametrize(
    "terminal", ["absent", "fanout", "event", "scheduled", "redirect"]
)
@pytest.mark.parametrize("optimize", [False, True])
def test_scenario_only_emits_isolated_signed_results(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    terminal: str,
    optimize: bool,
) -> None:
    """The live worker must refuse any graph that might publish an operational action."""
    from galadril_inference.storage.local import LocalLoader

    def artifacts(**_options: object) -> LocalLoader:
        return LocalLoader(tmp_path)

    monkeypatch.setattr(inference, "S3Loader", artifacts)
    monkeypatch.setattr(inference, "_INFERENCE_ENGINES", {})
    config = _config()
    model = "galadril_inference.models.statistics.RobustLocation"
    config.sources[0].parser = "text"
    config.pipeline = [
        PipelineStepConfig(
            step="embed",
            type="inference",
            input_from=["source"],
            model=model,
            ontology_required=True,
            params={
                "gol_symbol_key": "test::Sample",
                "gol_transfer_symbol_key": "test::Sample",
                "partition": {
                    "version": "1.0.0",
                    "features": ["value"],
                    "axes": [
                        {"kind": "relation", "field": "groups"},
                        {
                            "kind": "h3",
                            "field": "lat",
                            "longitude": "lon",
                            "resolution": 9,
                        },
                    ],
                },
                "scenario": {
                    "version": 1,
                    "levels": [0, 1, 2],
                    "variables": [
                        {
                            "name": "reading",
                            "field": "value",
                            "mutable": True,
                            "min": 0,
                            "max": 20,
                        },
                        {"name": "location", "metric": "location"},
                        {"name": "balance", "value": 0},
                        {"name": "predicted", "value": 0},
                    ],
                    "stages": [
                        {
                            "id": "rerun",
                            "method": "partition",
                            "version": "1",
                            "inputs": {"value": "reading"},
                            "outputs": {"location": "predicted"},
                        },
                        {
                            "id": "difference",
                            "method": "linear",
                            "version": "1",
                            "inputs": {"x": "predicted", "base": "location"},
                            "outputs": {"result": "balance"},
                            "options": {"weights": {"x": 1, "base": -1}},
                        },
                    ],
                    "observe": ["balance"],
                    "variants": [
                        {
                            "name": "stress",
                            "changes": [{"variable": "reading", "value": 9}],
                        }
                    ],
                },
            },
        )
    ]
    if optimize:
        scenario = _JSON_OBJECT.validate_python(
            config.pipeline[0].params["scenario"]
        )
        scenario.update(
            budget=16384,
            optimization={
                "version": 1,
                "validation": 8,
                "decisions": [
                    {"name": "amount", "variable": "reading", "values": [4, 9]}
                ],
                "objectives": [
                    {
                        "name": "offset",
                        "direction": "min",
                        "measure": {"metric": "balance", "level": 2},
                    }
                ],
            },
        )
        config.pipeline[0].params["scenario"] = scenario
    if terminal != "absent":
        config.pipeline.append(
            PipelineStepConfig(
                step="store",
                type="sink",
                input_from=["embed"],
                ontology_required=True,
                params={
                    "gol_event_symbol_key": "test::Sample",
                    "gol_transfer_symbol_key": "test::Sample",
                    "gol_symbol_key": "test::Sample",
                },
            )
        )
    if terminal == "fanout":
        config.pipeline.append(
            PipelineStepConfig(step="other", type="sink", input_from=["embed"])
        )
    # Registry publications pass through PipelineConfig before entering the worker.
    config = VisionConfig.with_pipeline(
        config.model_dump(),
        config.model_dump(
            include={"name", "pipeline", "sources"},
            exclude_none=True,
            mode="json",
        ),
    )
    if terminal == "scheduled":
        config.pipeline[0].params.update(trigger="cron", cron="* * * * *")
    if terminal == "redirect":
        config.pipeline[-1].params["url"] = "https://example.invalid"
    control: dict[str, JsonValue] = {}

    class Reader(_PartitionGateway):
        async def partition_read(
            self,
            request: GolRequest,
            selected: GolLease,
            admission: str,
            operation: str,
        ) -> dict[str, JsonValue]:
            assert operation == "scope"
            return control

    worker = PublishedWorker(_PROFILE, config, Reader())
    try:
        worker.load(model)
        command = _command(record_id="observation")
        command["occurred_at"] = "2025-01-01T00:00:00Z"
        payload = command["payload"]
        assert isinstance(payload, dict)
        record = payload["record"]
        assert isinstance(record, dict)
        record["raw_payload"] = {
            "content": '[{"groups":[{"id":"north","type":"test::Group@1.0.0"}],"lat":37.775938728915946,"lon":-122.41795063018799,"value":7}]'
        }
        result = worker.execute("embed", command)
        if terminal != "event":
            assert result["type"] == "failed"
            return
        assert result["type"] == "completed", result
        output = _JSON_OBJECT.validate_python(result["output"])
        event = _JSON_OBJECT.validate_python(
            _JSON_OBJECT.validate_python(output["record"])["gol_value"]
        )
        encoded = event["partition_report"]
        assert isinstance(encoded, str)
        report = _JSON_OBJECT.validate_json(encoded)
        assert report["aggregate"] == {"location": 7}
        outcome = _JSON_OBJECT.validate_python(report["scenario"])
        tables = _JSON_OBJECT.validate_python(outcome["tables"])
        if optimize:
            proof = _JSON_OBJECT.validate_python(outcome["optimization"])
            assert proof["evaluated"] == 2
            assert proof["selected"] is not None
            solutions = tables["scenario_solutions"]
            assert isinstance(solutions, list)
            assert [
                (row["decision_amount"], row["objective_offset"])
                for row in solutions
                if isinstance(row, dict) and row["selected"] == 1
            ] == [(4, -3)]
            nodes = report["nodes"]
            assert isinstance(nodes, list) and isinstance(nodes[0], dict)
            content = _JSON_OBJECT.validate_python(record["raw_payload"])[
                "content"
            ]
            assert isinstance(content, str)
            control.update(
                request_id=str(uuid4()),
                overrides={},
                rows=TypeAdapter(list[JsonValue]).validate_json(content),
                prior=report,
                decision={
                    "version": 1,
                    "kind": "register",
                    "protocol": {
                        "indicator": "balance",
                        "nodes": [nodes[0]["key"]],
                        "population": "jobs",
                        "objective": "min",
                        "threshold": 2,
                        "horizon_ms": 100,
                        "grace_ms": 0,
                        "cost_weight": 0,
                        "design": "observational",
                        "assumptions": [],
                        "method": "paired_policy",
                        "method_version": "1",
                    },
                },
            )
            record["raw_payload"] = {"content": "{}"}
            command["occurred_at"] = "2025-01-02T00:00:00Z"
            registered = worker.execute("embed", command)
            assert registered["type"] == "completed", registered
            event_output = _JSON_OBJECT.validate_python(registered["output"])
            stored = _JSON_OBJECT.validate_python(
                _JSON_OBJECT.validate_python(event_output["record"])[
                    "gol_value"
                ]
            )
            retained = stored["partition_report"]
            assert isinstance(retained, str)
            linked = _JSON_OBJECT.validate_json(retained)
            assert linked["scenario"] == outcome
            assert linked["parent_run"] == report["run_id"]
            memory = _JSON_OBJECT.validate_python(linked["decision"])
            assert (
                memory["origin"] == report["run_id"]
                and memory["proof"] == proof["proof"]
            )
            assert memory["phase"] == "registered"
            invalid_inputs: tuple[dict[str, JsonValue], ...] = (
                {"scenario": {}},
                {"overrides": {"a" * 32: "keep"}},
                {"prior": None},
                {"prior": {**report, "data_digest": "a" * 64}},
                {"prior": linked, "decision": None},
            )
            for invalid in invalid_inputs:
                saved = control.copy()
                control.update(_JSON_OBJECT.validate_python(invalid))
                assert worker.execute("embed", command)["type"] == "failed"
                control.clear()
                control.update(saved)
        else:
            assert "optimization" not in outcome
        rows = tables["scenario_outcomes"]
        assert isinstance(rows, list)
        assert [row["delta"] for row in rows if isinstance(row, dict)] == [
            0,
            0,
            0,
            2,
            2,
            2,
        ]
    finally:
        worker.drain()
    config.pipeline.pop()
    _check_partition_sink(config, output, monkeypatch)


def test_published_partition_inference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise the ordinary worker, real model discovery, H3, output and denial."""
    from galadril_inference.storage.local import LocalLoader

    def artifacts(**_options: object) -> LocalLoader:
        return LocalLoader(tmp_path)

    monkeypatch.setattr(inference, "S3Loader", artifacts)
    monkeypatch.setattr(inference, "_INFERENCE_ENGINES", {})
    config = _config()
    model = "galadril_inference.models.statistics.RobustLocation"
    config.pipeline[0] = PipelineStepConfig(
        step="embed",
        type="inference",
        input_from=["source"],
        model=model,
        ontology_required=True,
        params={
            "gol_symbol_key": "test::Sample",
            "gol_transfer_symbol_key": "test::Sample",
            "partition": {
                "version": "1.0.0",
                "features": ["value"],
                "axes": [
                    {"kind": "relation", "field": "groups"},
                    {
                        "kind": "h3",
                        "field": "lat",
                        "longitude": "lon",
                        "resolution": 9,
                    },
                ],
            },
        },
    )
    control: dict[str, JsonValue] = {}

    class Reader(_PartitionGateway):
        async def partition_read(
            self,
            request: GolRequest,
            selected: GolLease,
            admission: str,
            operation: str,
        ) -> dict[str, JsonValue]:
            assert active_gol_lease() is selected
            assert (request.block_id, admission, operation) == (
                "embed",
                "accepted",
                "scope",
            )
            return control

    worker = PublishedWorker(_PROFILE, config, Reader())
    try:
        worker.load(model)
        command = _command(record_id="observation")
        command["occurred_at"] = "2024-01-01T00:00:00.001999Z"
        payload = command["payload"]
        assert isinstance(payload, dict)
        record = payload["record"]
        assert isinstance(record, dict)
        record["raw_payload"] = {
            "content": '[{"groups":[{"id":"north","type":"test::Group@1.0.0"}],"lat":37.775938728915946,"lon":-122.41795063018799,"value":7}]'
        }
        result = worker.execute("embed", command)
        assert result["type"] == "completed", result
        output = _JSON_OBJECT.validate_python(result["output"])
        event = _JSON_OBJECT.validate_python(
            _JSON_OBJECT.validate_python(output["record"])["gol_value"]
        )
        encoded = event["partition_report"]
        assert isinstance(encoded, str)
        report = _JSON_OBJECT.validate_json(encoded)
        assert report["aggregate"] == {"location": 7}
        assert "8928308280fffff" in encoded and "private" not in encoded
        assert report["generation"] == "generation"
        assert report["observed_ms"] == 1704067200001
        assert "north" in encoded and "test::Group@" not in encoded

        nodes = report["nodes"]
        assert isinstance(nodes, list) and isinstance(nodes[0], dict)
        root = nodes[0]["key"]
        assert isinstance(root, str)
        original = record["raw_payload"]
        control.update(
            request_id=str(uuid4()),
            rows=[
                {
                    "groups": [{"id": "north", "type": "test::Group@1.0.0"}],
                    "lat": 37.775938728915946,
                    "lon": -122.41795063018799,
                    "value": 7,
                }
            ],
            prior=report,
            overrides={root: "keep"},
        )
        record["raw_payload"] = {"content": '{"ignored":"worker input"}'}
        replayed = worker.execute("embed", command)
        assert replayed["type"] == "completed", replayed
        replayed_output = _JSON_OBJECT.validate_python(replayed["output"])
        replayed_event = _JSON_OBJECT.validate_python(
            _JSON_OBJECT.validate_python(replayed_output["record"])["gol_value"]
        )
        retained = replayed_event["partition_report"]
        assert isinstance(retained, str)
        cut = _JSON_OBJECT.validate_json(retained)
        assert cut["parent_run"] == report["run_id"]
        assert cut["request_id"] == control["request_id"]
        assert isinstance(cut["nodes"], list) and len(cut["nodes"]) == 1
        control.update(prior=cut, branches=[report], overrides={root: "split"})
        joined = worker.execute("embed", command)
        assert joined["type"] == "completed", joined
        control["branches"] = [{**report, "generation": "other"}]
        assert worker.execute("embed", command)["type"] == "failed"
        control["branches"] = []
        control["prior"] = {**report, "data_digest": "a" * 64}
        assert worker.execute("embed", command)["type"] == "failed"
        control["prior"] = None
        control["overrides"] = {}
        assert worker.execute("embed", command)["type"] == "completed"
        control["branches"] = [report]
        assert worker.execute("embed", command)["type"] == "failed"
        control["branches"] = []
        control["rows"] = [{"value": 1}]
        assert worker.execute("embed", command)["type"] == "failed"
        record["raw_payload"] = original

        with monkeypatch.context() as mismatch:
            mismatch.setattr(
                partition, "active_gol_source_object_id", lambda: "raw:other"
            )
            assert worker.execute("embed", command)["type"] == "failed"
        prediction_fields = {
            key: report[key] for key in Report.model_fields if key in report
        }
        for changes in (
            {"model": "wrong"},
            {"aggregate": {f"v{i}": [1.0] * 1024 for i in range(40)}},
        ):
            prediction = PredictionResult(
                model,
                "1.0.0",
                {"partition": {**prediction_fields, **changes}},
            )
            with monkeypatch.context() as mismatch:
                mismatch.setattr(
                    partition,
                    "predict_with_admission",
                    AsyncMock(return_value=prediction),
                )
                assert worker.execute("embed", command)["type"] == "failed"

        with monkeypatch.context() as storage:
            assert isinstance(original, dict)
            content = original["content"]
            assert isinstance(content, str)
            read = AsyncMock(
                return_value=(content.encode(), "application/json")
            )
            storage.setattr(builtin.S3Client, "get_object_with_metadata", read)
            record["raw_payload"] = {}
            assert worker.execute("embed", command)["type"] == "failed"
            read.assert_not_awaited()
            body = content.encode()
            digest = hashlib.sha256(body).hexdigest()
            record["payload_ref"] = {
                "uri": record["storage_path"],
                "hash_algorithm": "SHA256",
                "content_hash": digest,
                "size_bytes": len(body),
                "media_type": "application/json",
            }
            for _ in range(2):
                remote = worker.execute("embed", command)
                assert remote["type"] == "completed", remote
                read.assert_awaited_with(
                    "tenant_a/raw/source.txt",
                    max_bytes=4_194_304,
                    admission=AdmittedObject(
                        "tenant_a", digest, len(body), "application/json"
                    ),
                )
            assert read.await_count == 2
            record["storage_path"] = "s3://unrelated/tenant_a/raw/source.txt"
            assert worker.execute("embed", command)["type"] == "failed"
            assert read.await_count == 2
            record["storage_path"] = "s3://raw/tenant_a/raw/source.txt"
            del record["payload_ref"]
            record["raw_payload"] = original

        def output_id(value: object) -> str:
            result = _JSON_OBJECT.validate_python(value)
            record_id = _JSON_OBJECT.validate_python(result["record"])[
                "record_id"
            ]
            assert isinstance(record_id, str)
            return record_id

        assert output_id(output) == report["run_id"]
        assert output_id(output) == output_id(
            worker.execute("embed", command)["output"]
        )
        record["raw_payload"] = {
            "content": '[{"groups":[{"id":"north","type":"test::Group@1.0.0"}],"lat":0,"lon":0,"value":1}]'
        }
        assert output_id(output) != output_id(
            worker.execute("embed", command)["output"]
        )
        record["raw_payload"] = {
            "content": '[{"groups":[{"id":"north","type":"test::Group@1.0.0"}],"lat":0,"lon":0,"value":1,"private":3}]'
        }
        assert worker.execute("embed", command)["type"] == "failed"
        assert (
            worker.execute("embed", _command(admission="denied"))["type"]
            == "failed"
        )
    finally:
        worker.drain()
    _check_partition_sink(config, output, monkeypatch)


@pytest.mark.parametrize(
    ("estimator", "last", "aggregate"),
    [
        ("PooledMean", {"mean": 8.0}, {"mean": 6.0}),
        (
            "WindowSmoother",
            {"level": 6.0, "direction": "up"},
            {"level": 6.0, "direction": "initial"},
        ),
    ],
)
def test_published_composition(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    estimator: str,
    last: dict[str, JsonValue],
    aggregate: dict[str, JsonValue],
) -> None:
    """Run the same graph with sibling reconciliation or ordered context."""
    from galadril_inference.storage.local import LocalLoader

    def artifacts(**_options: object) -> LocalLoader:
        return LocalLoader(tmp_path)

    monkeypatch.setattr(inference, "S3Loader", artifacts)
    monkeypatch.setattr(inference, "_INFERENCE_ENGINES", {})
    config = _config()
    model = f"galadril_inference.models.statistics.{estimator}"
    config.pipeline[0] = PipelineStepConfig(
        step="embed",
        type="inference",
        input_from=["source"],
        model=model,
        ontology_required=True,
        params={
            "gol_symbol_key": "test::Sample",
            "gol_transfer_symbol_key": "test::Sample",
            "partition": {
                "version": "1.0.0",
                "features": ["value"],
                "workers": 2,
                "axes": [{"kind": "time", "field": "tick", "width": 10}],
            },
        },
    )
    worker = PublishedWorker(_PROFILE, config, _PartitionGateway())
    try:
        worker.load(model)
        command = _command(record_id="observation")
        payload = command["payload"]
        assert isinstance(payload, dict)
        record = payload["record"]
        assert isinstance(record, dict)
        record["raw_payload"] = {
            "content": '[{"tick":"10","lat":0,"lon":0,"value":10},{"tick":"1","lat":0,"lon":0,"value":2}]'
        }
        result = worker.execute("embed", command)
        assert result["type"] == "completed", result
        output = _JSON_OBJECT.validate_python(result["output"])
        event = _JSON_OBJECT.validate_python(
            _JSON_OBJECT.validate_python(output["record"])["gol_value"]
        )
        encoded = event["partition_report"]
        assert isinstance(encoded, str)
        report = _JSON_OBJECT.validate_json(encoded)
        assert report["aggregate"] == aggregate
        nodes = report["nodes"]
        assert isinstance(nodes, list) and len(nodes) == 3
        estimate = _JSON_OBJECT.validate_python(nodes[-1])["estimate"]
        assert _JSON_OBJECT.validate_python(estimate)["values"] == last
    finally:
        worker.drain()
    _check_partition_sink(config, output, monkeypatch)


def test_native_causal_route_binds_forecast_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Local dispatch uses the command clock and refuses an unbound outcome."""
    from galadril_vision.causal.runner import AmarthCausalRunner

    config = _config(StepType.CAUSAL)
    factory = builtin.BuiltinAdapterFactory()
    command = PipelineCommand.model_validate(
        _command(step_type=StepType.CAUSAL)
    )
    client = PostgresClient(config.postgres)
    stores = PostgresStores(
        client,
        VectorStore(client, config.postgres),
        GraphStore(client, config.postgres),
    )
    run = AsyncMock(return_value={"status": "succeeded"})
    monkeypatch.setattr(AmarthCausalRunner, "run", run)
    monkeypatch.setattr(
        builtin, "get_pg_stores", AsyncMock(return_value=stores)
    )

    async def execute() -> dict[str, JsonValue]:
        (step,) = config.to_pipeline_config().pipeline
        return await factory(config)[step.step].execute(command, step)

    with pytest.raises(CommandProcessingError, match="amarth_target_outcome"):
        asyncio.run(execute())
    config.pipeline[0].params = {
        "amarth_target_outcome": "forecast.trend",
        "partition_input": {
            "pipeline": "prior",
            "step": "estimate",
            "run_id": "c" * 64,
            "revision": "a" * 32,
            "node": "d" * 32,
            "tick_unit": "s",
            "alias": "forecast",
        },
    }
    assert asyncio.run(execute()) == {"data": {"status": "succeeded"}}
    run.assert_awaited_once_with(at=command.occurred_at)


def test_published_causal_step_reauthorizes_the_pinned_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only the deployed block may select a report before causal cache access."""
    config = _config(StepType.CAUSAL)
    config.pipeline[0].params = {
        "amarth_target_outcome": "forecast.trend",
        "partition_input": {
            "pipeline": "prior",
            "step": "estimate",
            "run_id": "c" * 64,
            "revision": "a" * 32,
            "node": "d" * 32,
            "tick_unit": "s",
            "alias": "forecast",
        },
    }
    calls: list[tuple[str, str, str]] = []

    class DeniedReader(_Gateway):
        async def partition_read(
            self,
            request: GolRequest,
            selected: GolLease,
            admission: str,
            operation: str,
        ) -> Never:
            assert active_gol_lease() is selected
            calls.append((request.block_id, admission, operation))
            raise GolDenied("Revoked result")

    monkeypatch.setattr(PostgresClient, "connect", AsyncMock())
    worker = PublishedWorker(_PROFILE, config, DeniedReader())
    worker.load(NO_MODEL)
    try:
        command = _command(
            step_type=StepType.CAUSAL,
            data={"partition_input": {"step": "other"}},
        )
        reply = worker.execute(
            "embed",
            {
                "command": command,
                "execution_fence": {"lease_token": str(uuid4())},
            },
        )
        assert reply["type"] == "failed"
        assert calls == [("embed", "accepted", "result")]
    finally:
        worker.drain()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
