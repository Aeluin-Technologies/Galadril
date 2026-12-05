"""Regression checks for published revision loading and deployment isolation."""

from __future__ import annotations

import asyncio
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import grpc
import pytest
from faststream.confluent import KafkaBroker, TestKafkaBroker
from galadril_registry_api import (
    PipelineArtifact,
    RegistryClient,
    TenantValidation,
)
from galadril_vision.common.config import VisionConfig
from galadril_vision.common.pipelines import (
    PipelinePending,
    PipelineRuntimeRegistry,
    PipelineUnavailable,
    load_published_pipeline,
    pipeline_from_artifact,
    wait_for_published_pipeline,
)
from galadril_vision.common.schemas import CanonicalRecord
from galadril_vision.streaming.app import ServiceRole, build_stream_app
from galadril_vision.streaming.codec import AvroMessageDecoder
from galadril_vision.streaming.handlers import AvroEnvelope, IngressHandler
from galadril_vision.streaming.topics import TopicLayout


def bootstrap() -> VisionConfig:
    return VisionConfig.model_validate(
        {
            "name": "service",
            "connectors": {
                "kafka": {
                    "brokers": ["kafka:9092"],
                    "schema_registry": "http://kafka:8081",
                    "consumer_group": "test",
                },
                "s3": {
                    "endpoint": "http://s3:9000",
                    "access_key": "a",
                    "secret_key": "b",
                    "region": "us-east-1",
                    "bucket": "raw",
                },
                "postgres": {
                    "database": "test",
                    "host": "postgres",
                    "user": "app",
                    "password": "secret",
                },
                "spicedb": {"endpoint": "spicedb:50051", "token": "secret"},
            },
            "registry": {"endpoint": "http://registry:50052"},
        }
    )


def test_published_loader_scopes_transaction_and_pins_runtime_identity() -> (
    None
):
    client = MagicMock(spec=RegistryClient)
    get_pipeline = AsyncMock(
        return_value=PipelineArtifact(
            pipeline_id="daily",
            revision_id="a" * 32,
            definition_json=b'{"name":"daily","sources":[],"pipeline":[]}',
        )
    )
    client.get_runtime_pipeline = get_pipeline
    close = AsyncMock()
    client.close = close
    client.validate_tenants = AsyncMock(
        return_value=(TenantValidation("tenant_a", exists=True),)
    )
    with patch(
        "galadril_vision.common.pipelines.RegistryClient", return_value=client
    ):
        config = asyncio.run(
            load_published_pipeline(bootstrap(), "tenant_a", "daily", "a" * 32)
        )
    assert config.runtime_tenant_id == "tenant_a"
    assert config.name == f"tenant_a/daily/{'a' * 32}"
    assert config.ontology_pipeline_id == "daily"
    get_pipeline.assert_awaited_once_with("tenant_a", "daily", "a" * 32)
    close.assert_awaited_once()


@pytest.mark.parametrize(
    ("pipeline_id", "revision_id"),
    [("other", "a" * 32), ("daily", "b" * 32)],
)
def test_pinned_loader_rejects_mismatched_response(
    pipeline_id: str, revision_id: str
) -> None:
    client = MagicMock(spec=RegistryClient)
    get_pipeline = AsyncMock(
        return_value=PipelineArtifact(
            pipeline_id=pipeline_id,
            revision_id=revision_id,
            definition_json=b'{"name":"daily","sources":[],"pipeline":[]}',
        )
    )
    client.get_runtime_pipeline = get_pipeline
    close = AsyncMock()
    client.close = close
    client.validate_tenants = AsyncMock(
        return_value=(TenantValidation("tenant_a", exists=True),)
    )
    with patch(
        "galadril_vision.common.pipelines.RegistryClient", return_value=client
    ):
        with pytest.raises(PipelineUnavailable, match="identity"):
            asyncio.run(
                load_published_pipeline(
                    bootstrap(), "tenant_a", "daily", "a" * 32
                )
            )
    close.assert_awaited_once()


@pytest.mark.parametrize("data", [b"{", b"[]"])
def test_registry_artifact_requires_a_json_object(data: bytes) -> None:
    artifact = PipelineArtifact("daily", "a" * 32, data)

    with pytest.raises(PipelineUnavailable, match="Invalid published pipeline"):
        pipeline_from_artifact(bootstrap(), "tenant_a", artifact)


def test_missing_publication_fails_closed() -> None:
    client = MagicMock(spec=RegistryClient)
    client.list_published_pipelines = AsyncMock(return_value=())
    close = AsyncMock()
    client.close = close
    client.validate_tenants = AsyncMock(
        return_value=(TenantValidation("tenant_b", exists=True),)
    )
    with patch(
        "galadril_vision.common.pipelines.RegistryClient", return_value=client
    ):
        with pytest.raises(PipelinePending):
            asyncio.run(
                load_published_pipeline(bootstrap(), "tenant_b", "daily")
            )


def test_missing_tenant_waits_without_loading_a_pipeline() -> None:
    client = MagicMock(spec=RegistryClient)
    list_pipelines = AsyncMock()
    client.list_published_pipelines = list_pipelines
    close = AsyncMock()
    client.close = close
    client.validate_tenants = AsyncMock(
        return_value=(TenantValidation("tenant_a", exists=False),)
    )
    with patch(
        "galadril_vision.common.pipelines.RegistryClient", return_value=client
    ):
        with pytest.raises(PipelinePending):
            asyncio.run(
                load_published_pipeline(bootstrap(), "tenant_a", "daily")
            )
    list_pipelines.assert_not_awaited()
    close.assert_awaited_once()


@pytest.mark.parametrize("cancelled", [False, True])
def test_registry_close_failure_preserves_pending_or_cancelled_lookup(
    cancelled: bool,
) -> None:
    client = MagicMock(spec=RegistryClient)
    client.validate_tenants = AsyncMock(
        return_value=(TenantValidation("tenant_a", exists=True),)
    )
    client.list_published_pipelines = (
        AsyncMock(side_effect=asyncio.CancelledError)
        if cancelled
        else AsyncMock(return_value=())
    )
    close = AsyncMock(side_effect=RuntimeError("close failed"))
    client.close = close

    with (
        patch(
            "galadril_vision.common.pipelines.RegistryClient",
            return_value=client,
        ),
        pytest.raises(asyncio.CancelledError if cancelled else PipelinePending),
    ):
        asyncio.run(load_published_pipeline(bootstrap(), "tenant_a", "daily"))

    close.assert_awaited_once()


def test_unexpected_registry_failure_preserves_cause() -> None:
    failure = OSError("connection interrupted")
    client = MagicMock(spec=RegistryClient)
    client.validate_tenants = AsyncMock(side_effect=failure)
    close = AsyncMock()
    client.close = close

    with (
        patch(
            "galadril_vision.common.pipelines.RegistryClient",
            return_value=client,
        ),
        pytest.raises(PipelineUnavailable, match="Unable to load") as raised,
    ):
        asyncio.run(load_published_pipeline(bootstrap(), "tenant_a", "daily"))

    assert raised.value.__cause__ is failure
    close.assert_awaited_once()


class _RegistryError(grpc.RpcError):
    def __init__(self, status: grpc.StatusCode) -> None:
        self._status = status

    def code(self) -> grpc.StatusCode:
        return self._status


@pytest.mark.parametrize("status", list(grpc.StatusCode))
def test_registry_retries_only_transient_or_missing_resources(
    status: grpc.StatusCode,
) -> None:
    client = MagicMock(spec=RegistryClient)
    close = AsyncMock()
    client.close = close
    client.validate_tenants = AsyncMock(side_effect=_RegistryError(status))
    pending = status in (
        grpc.StatusCode.UNAVAILABLE,
        grpc.StatusCode.DEADLINE_EXCEEDED,
        grpc.StatusCode.NOT_FOUND,
    )
    with patch(
        "galadril_vision.common.pipelines.RegistryClient", return_value=client
    ):
        with pytest.raises(PipelineUnavailable) as failure:
            asyncio.run(
                load_published_pipeline(bootstrap(), "tenant_a", "daily")
            )
    assert isinstance(failure.value, PipelinePending) is pending
    close.assert_awaited_once()


@pytest.mark.parametrize(
    "validation",
    [(), (TenantValidation("another_tenant", exists=True),)],
)
def test_invalid_tenant_validation_is_fatal(
    validation: tuple[TenantValidation, ...],
) -> None:
    client = MagicMock(spec=RegistryClient)
    list_pipelines = AsyncMock()
    client.list_published_pipelines = list_pipelines
    close = AsyncMock()
    client.close = close
    client.validate_tenants = AsyncMock(return_value=validation)
    with patch(
        "galadril_vision.common.pipelines.RegistryClient", return_value=client
    ):
        with pytest.raises(PipelineUnavailable) as failure:
            asyncio.run(
                load_published_pipeline(bootstrap(), "tenant_a", "daily")
            )
    assert not isinstance(failure.value, PipelinePending)
    list_pipelines.assert_not_awaited()
    close.assert_awaited_once()


def test_startup_wait_preserves_scope_and_caps_backoff() -> None:
    config = bootstrap()
    load = AsyncMock(
        side_effect=[PipelinePending("pending") for _ in range(8)] + [config]
    )
    sleep = AsyncMock()
    with (
        patch("galadril_vision.common.pipelines.load_published_pipeline", load),
        patch("galadril_vision.common.pipelines.asyncio.sleep", sleep),
    ):
        resolved = asyncio.run(
            wait_for_published_pipeline(config, "tenant_a", "daily", "a" * 32)
        )
    assert resolved is config
    assert load.await_count == 9
    for call in load.await_args_list:
        assert call.args == (config, "tenant_a", "daily", "a" * 32)
    assert [call.args[0] for call in sleep.await_args_list] == [
        1.0,
        2.0,
        4.0,
        8.0,
        16.0,
        30.0,
        30.0,
        30.0,
    ]


def test_startup_retries_an_unresponsive_registry() -> None:
    config = bootstrap()
    attempts = 0

    async def load(*_args: object) -> VisionConfig:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            await asyncio.Event().wait()
        return config

    async def exercise() -> VisionConfig:
        return await asyncio.wait_for(
            wait_for_published_pipeline(config, "tenant_a", "daily"), 1.0
        )

    sleep = AsyncMock()
    with (
        patch("galadril_vision.common.pipelines.load_published_pipeline", load),
        patch(
            "galadril_vision.common.pipelines._PUBLICATION_ATTEMPT_TIMEOUT",
            0.01,
        ),
        patch("galadril_vision.common.pipelines.asyncio.sleep", sleep),
        patch("galadril_vision.common.pipelines.logger.warning") as warning,
    ):
        assert asyncio.run(exercise()) is config
    assert attempts == 2
    sleep.assert_awaited_once_with(1.0)
    warning.assert_called_once_with(
        "pipeline_publication_pending",
        tenant_id="tenant_a",
        pipeline_id="daily",
        revision_id=None,
        reason="Registry publication lookup timed out",
        attempt=1,
        retry_seconds=1.0,
    )


@pytest.mark.parametrize(
    "error", [PipelineUnavailable("invalid"), asyncio.CancelledError()]
)
def test_startup_does_not_retry_fatal_errors_or_cancellation(
    error: BaseException,
) -> None:
    with (
        patch(
            "galadril_vision.common.pipelines.load_published_pipeline",
            AsyncMock(side_effect=error),
        ) as load,
        patch(
            "galadril_vision.common.pipelines.asyncio.sleep", AsyncMock()
        ) as sleep,
    ):
        with pytest.raises(type(error)):
            asyncio.run(
                wait_for_published_pipeline(bootstrap(), "tenant_a", "daily")
            )
    load.assert_awaited_once()
    sleep.assert_not_awaited()


@pytest.mark.parametrize(
    "tenant", ["", "../tenant_b", "tenant_a/tenant_b", " tenant_a"]
)
def test_invalid_tenant_never_opens_database(tenant: str) -> None:
    with patch("galadril_vision.common.pipelines.RegistryClient") as connect:
        with pytest.raises(PipelineUnavailable):
            asyncio.run(load_published_pipeline(bootstrap(), tenant, "daily"))
    connect.assert_not_called()


def test_runtime_registry_routes_each_tenant_without_cross_tenant_fallback() -> (
    None
):
    first = _published_config("tenant_a", "daily", "a" * 32, "camera")
    companion = _published_config("tenant_a", "archive", "c" * 32, "camera")
    second = _published_config("tenant_b", "daily", "b" * 32, "camera")
    registry = PipelineRuntimeRegistry((first, companion, second))

    assert registry.for_ingress("tenant_a", "camera") == (first, companion)
    assert registry.for_ingress("tenant_b", "camera") == (second,)
    assert registry.for_ingress("tenant_c", "camera") == ()
    assert registry.for_command("tenant_a", first.name) is first
    with pytest.raises(PipelineUnavailable):
        registry.for_command("tenant_b", first.name)


@pytest.mark.parametrize(
    ("revision", "deployed"), [("a" * 32, True), ("b" * 32, False)]
)
def test_shared_ingress_dispatches_only_the_deployed_revision(
    revision: str, deployed: bool
) -> None:
    first = _published_config("tenant_a", "daily", "a" * 32, "camera")
    companion = _published_config("tenant_a", "archive", "c" * 32, "camera")
    second = _published_config("tenant_b", "daily", "b" * 32, "camera")
    handle_records = {
        pipeline.name: AsyncMock(return_value=())
        for pipeline in (first, companion, second)
    }

    reject = AsyncMock(return_value=())

    def handler_for(*, pipeline: str, **_settings: object) -> MagicMock:
        return MagicMock(
            spec=IngressHandler,
            handle_record=handle_records[pipeline],
            reject=reject,
        )

    record = CanonicalRecord(
        record_id="record",
        tenant_id="tenant_a",
        source="camera",
        input_type="image",
    )
    envelope = AvroEnvelope(
        source_id="schema-type",
        topic="raw",
        tenant_id="tenant_a",
        pipeline_id="daily",
        revision_id=revision,
        payload={},
    )

    async def publish_to_ingress() -> None:
        decode = AsyncMock(
            spec=AvroMessageDecoder,
            return_value=envelope.model_dump(mode="json"),
        )
        with (
            patch("galadril_vision.streaming.app.IngressHandler", handler_for),
            patch(
                "galadril_vision.streaming.app.AvroMessageDecoder",
                return_value=decode,
            ),
            patch(
                "galadril_vision.streaming.app.EventNormalizer.normalize",
                return_value=record.model_dump(mode="json"),
            ),
        ):
            app = build_stream_app(
                first,
                role=ServiceRole.INGRESS,
                pipelines=(first, companion, second),
            )
            broker = app.broker
            assert isinstance(broker, KafkaBroker)
            async with TestKafkaBroker(broker) as kafka:
                await kafka.publish(b"test Avro frame", "raw")
        decode.assert_awaited_once()

    asyncio.run(publish_to_ingress())

    if deployed:
        handle_records[first.name].assert_awaited_once_with(
            envelope, record, started_at=ANY, source_id="camera"
        )
        reject.assert_not_awaited()
    else:
        handle_records[first.name].assert_not_awaited()
        reject.assert_awaited_once_with(envelope, ANY, started_at=ANY)
    handle_records[companion.name].assert_not_awaited()
    handle_records[second.name].assert_not_awaited()


def _definition(source_id: str) -> dict[str, object]:
    return {
        "name": "stored-name-is-not-authoritative",
        "sources": [
            {
                "id": source_id,
                "topic": "raw",
                "match_pattern": ".*",
                "schema_path": "schemas/raw.avsc",
            }
        ],
        "pipeline": [],
    }


def _published_config(
    tenant: str, pipeline: str, revision: str, source_id: str
) -> VisionConfig:
    config = VisionConfig.with_pipeline(
        bootstrap().model_dump(), _definition(source_id)
    )
    config.name = f"{tenant}/{pipeline}/{revision}"
    config.runtime_tenant_id = tenant
    config.runtime_pipeline_id = pipeline
    config.runtime_revision_id = revision
    return config


def test_runtime_rejects_other_tenants_and_revisions() -> None:
    config = bootstrap()
    config.name = "tenant_a/daily/revision_a"
    config.runtime_tenant_id = "tenant_a"
    assert config.accepts_command("tenant_a", config.name)
    assert not config.accepts_command("tenant_b", config.name)
    assert not config.accepts_command(None, config.name)
    assert not config.accepts_command("tenant_a", "tenant_a/daily/revision_b")


def test_local_pipeline_keeps_its_stable_ontology_binding_id() -> None:
    config = bootstrap()
    assert config.ontology_pipeline_id == config.name


def test_ingress_never_routes_another_tenants_record() -> None:
    publish = AsyncMock()
    publisher = MagicMock(publish=publish)
    record = CanonicalRecord(
        record_id="record",
        tenant_id="tenant_b",
        source="camera",
        input_type="image",
    )
    handler = IngressHandler(
        pipeline="tenant_a/daily/rev",
        tenant_id="tenant_a",
        routes=MagicMock(),
        publisher=publisher,
        topics=TopicLayout(),
        metrics=MagicMock(),
    )
    with patch(
        "galadril_vision.streaming.handlers.EventNormalizer.normalize",
        return_value=record.model_dump(),
    ):
        commands = asyncio.run(
            handler.handle(
                AvroEnvelope(
                    source_id="source",
                    topic="raw",
                    tenant_id="tenant_b",
                    pipeline_id="daily",
                    revision_id="revision_b",
                    payload={},
                )
            )
        )
    assert commands == ()
    publish.assert_not_awaited()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
