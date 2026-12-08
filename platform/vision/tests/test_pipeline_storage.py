"""Regression checks for published revision loading and deployment isolation."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import grpc
import pytest
from galadril_registry_api import (
    PipelineArtifact,
    RegistryClient,
    TenantValidation,
)
from galadril_vision.common.config import VisionConfig
from galadril_vision.common.pipelines import (
    PipelinePending,
    PipelineUnavailable,
    load_published_pipeline,
    pipeline_from_artifact,
)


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


@pytest.mark.parametrize(
    "tenant", ["", "../tenant_b", "tenant_a/tenant_b", " tenant_a"]
)
def test_invalid_tenant_never_opens_database(tenant: str) -> None:
    with patch("galadril_vision.common.pipelines.RegistryClient") as connect:
        with pytest.raises(PipelineUnavailable):
            asyncio.run(load_published_pipeline(bootstrap(), tenant, "daily"))
    connect.assert_not_called()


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


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
