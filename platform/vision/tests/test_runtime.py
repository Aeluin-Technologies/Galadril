"""Tests for shared galadril-vision process initialization."""

from __future__ import annotations

import asyncio
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from galadril_vision.common.config import VisionConfig
from galadril_vision.runtime import configure_runtime, prepare_database


def _vision_config(*, telemetry_enabled: bool) -> VisionConfig:
    """Builds configuration for both service and gRPC worker processes."""
    return VisionConfig.model_validate(
        {
            "name": "vision-runtime-test",
            "connectors": {
                "kafka": {
                    "brokers": ["kafka:9092"],
                    "schema_registry": "http://schema-registry:8081",
                    "consumer_group": "vision-tests",
                },
                "s3": {
                    "endpoint": "http://minio:9000",
                    "access_key": "access",
                    "secret_key": "secret",
                    "region": "eu-west-3",
                    "bucket": "raw",
                    "staging_bucket": "staging",
                },
                "postgres": {
                    "database": "vision",
                    "host": "postgres:5432",
                    "user": "vision",
                    "password": "secret",
                },
                "spicedb": {
                    "endpoint": "spicedb:50051",
                    "token": "token",
                },
                "telemetry": {
                    "enabled": telemetry_enabled,
                    "otlp_endpoint": "http://otel:4317",
                    "environment": "test",
                    "version": "2.0.0",
                },
            },
        }
    )


def test_configure_runtime_sets_worker_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Propagates validated storage settings without initializing telemetry."""
    config = _vision_config(telemetry_enabled=False)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")

    with (
        patch("galadril_vision.runtime.configure_telemetry") as telemetry,
        patch("galadril_vision.runtime.configure_logging") as logging,
    ):
        configure_runtime(config, service_name="vision-runtime-test-cpu")

    telemetry.assert_not_called()
    logging.assert_called_once_with(
        default_level="DEBUG",
        enable_json_format=True,
        otlp_logger_provider=None,
    )
    assert os.environ["AWS_ACCESS_KEY_ID"] == "access"
    assert os.environ["AWS_SECRET_ACCESS_KEY"] == "secret"
    assert os.environ["AWS_DEFAULT_REGION"] == "eu-west-3"
    assert os.environ["AWS_REGION"] == "eu-west-3"
    assert os.environ["VISION_STAGING_BUCKET"] == "staging"
    assert (
        os.environ["ERU_SCRIBE_ENDPOINT"] == config.connectors.scribe_endpoint
    )


def test_configure_runtime_wires_otlp_logging_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Shares the telemetry logger provider with structured logging."""
    config = _vision_config(telemetry_enabled=True)
    provider = MagicMock()
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("LOG_LEVEL", "INFO")

    with (
        patch(
            "galadril_vision.runtime.configure_telemetry",
            return_value=(MagicMock(), MagicMock(), provider),
        ) as telemetry,
        patch("galadril_vision.runtime.configure_logging") as logging,
    ):
        configure_runtime(config, service_name="vision-runtime-test-cpu")

    telemetry.assert_called_once_with(
        service_name="vision-runtime-test-cpu",
        environment="test",
        version="2.0.0",
        otlp_endpoint="http://otel:4317",
        otlp_insecure=False,
    )
    logging.assert_called_once_with(
        default_level="INFO",
        enable_json_format=True,
        otlp_logger_provider=provider,
    )


def test_database_preparation_closes_its_pool_even_on_failure() -> None:
    import galadril_vision.runtime as runtime

    config = _vision_config(telemetry_enabled=False)
    client = MagicMock()
    client.connect = AsyncMock(side_effect=RuntimeError("schema rejected"))
    client.close = AsyncMock()
    with patch.object(
        runtime, "PostgresClient", return_value=client, create=True
    ):
        with pytest.raises(RuntimeError, match="schema rejected"):
            asyncio.run(runtime.prepare_database(config))
    client.connect.assert_awaited_once_with(
        initialize_database_infrastructure=True
    )
    client.close.assert_awaited_once_with()


@pytest.mark.parametrize(
    "startup_error",
    [RuntimeError("schema rejected"), asyncio.CancelledError("shutdown")],
)
def test_database_cleanup_preserves_the_original_outcome(
    startup_error: RuntimeError | asyncio.CancelledError,
) -> None:
    config = _vision_config(telemetry_enabled=False)
    client = MagicMock()
    client.connect = AsyncMock(side_effect=startup_error)
    client.close = AsyncMock(side_effect=RuntimeError("cleanup failed"))

    with patch("galadril_vision.runtime.PostgresClient", return_value=client):
        with pytest.raises(type(startup_error)) as failure:
            asyncio.run(prepare_database(config))

    assert failure.value is startup_error
    client.close.assert_awaited_once_with()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
