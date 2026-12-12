"""Cross-layer checks for pinned scientific execution on a CPU worker."""

from __future__ import annotations

import asyncio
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
from galadril_vision.adapters import builtin, inference, routing
from galadril_vision.adapters.builtin import BuiltinStepAdapter
from galadril_vision.adapters.memory import MemorySink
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
    worker = PublishedWorker(_PROFILE, _config(), gateway)
    try:
        yield worker, gateway
    finally:
        worker.drain()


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
        persist_calls += 1
        if persist_calls == 2:
            raise ExecutionFenceLost()
        return [True]

    monkeypatch.setattr(builtin, "sink_to_db_batch", persist)
    request: dict[str, JsonValue] = {
        "command": command,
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


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
