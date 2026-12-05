"""Cross-layer checks for pinned scientific execution on a CPU worker."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Never
from uuid import uuid4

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
from galadril_ontology import GolDenied, GolLease, GolRequest
from galadril_pipeline.config import StepType
from galadril_pipeline.events import PipelineCommand, ResourceClass
from galadril_scientific_worker.profiles import WorkerProfile
from galadril_scientific_worker.worker import (
    PublishedWorker,
    WorkerBindingError,
)
from galadril_vision.adapters import inference
from galadril_vision.common.config import VisionConfig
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

    def protected(self, *_args: object, **_kwargs: object) -> Never:
        raise AssertionError("Unexpected protected effect")

    def authorized_reads(self, *_args: object, **_kwargs: object) -> Never:
        raise AssertionError("Unexpected protected read")

    async def close(self) -> None:
        self.closed = True


def _config() -> VisionConfig:
    return VisionConfig.model_validate(
        {
            "name": _PROFILE.execution_id,
            "runtime_tenant_id": _PROFILE.tenant_id,
            "runtime_pipeline_id": _PROFILE.pipeline_id,
            "runtime_revision_id": _PROFILE.revision_id,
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
                    "type": "inference",
                    "model": _MODEL_NAME,
                    "input_from": ["source"],
                },
            ],
        }
    )


def _command(
    *,
    tenant_id: str = _PROFILE.tenant_id,
    execution_id: str = _PROFILE.execution_id,
    admission: str = "accepted",
) -> dict[str, JsonValue]:
    command = PipelineCommand(
        correlation_id=uuid4(),
        tenant_id=tenant_id,
        pipeline=execution_id,
        step=_PROFILE.step_id,
        step_type=StepType.INFERENCE,
        resource_class=ResourceClass.CPU,
        admission=admission,
        payload={
            "record": {
                "storage_path": "s3://raw/tenant_a/raw/source.txt",
                "raw_payload": {"content": "hello"},
            }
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


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
