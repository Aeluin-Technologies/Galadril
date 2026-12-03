"""Shared runtime initialization for FastStream and Ray processes."""

from __future__ import annotations

import os

from structlog.stdlib import get_logger

from galadril_vision.common.config import VisionConfig
from galadril_vision.connectors.postgres.client import PostgresClient
from galadril_vision.telemetry.logging import configure_logging
from galadril_vision.telemetry.tracing import configure_telemetry

logger = get_logger(__name__)


async def prepare_database(config: VisionConfig) -> None:
    """Provision shared search tables even while no pipeline is published.

    Preserve the provisioning failure or cancellation if releasing the
    temporary client also fails.
    """
    client = PostgresClient(config.postgres)
    try:
        await client.connect(initialize_database_infrastructure=True)
    except BaseException:
        try:
            await client.close()
        except Exception as error:
            logger.warning(
                "vision_database_startup_cleanup_failed",
                error_type=type(error).__name__,
            )
        raise
    else:
        await client.close()


def configure_runtime(
    config: VisionConfig, *, service_name: str | None = None
) -> None:
    """Configures observability and cloud credentials from validated settings."""
    log_level = os.getenv("LOG_LEVEL", "INFO")
    otlp_logger_provider = None
    effective_service_name = service_name or config.name

    if config.telemetry.enabled:
        _, _, otlp_logger_provider = configure_telemetry(
            service_name=effective_service_name,
            environment=config.telemetry.environment,
            version=config.telemetry.version,
            otlp_endpoint=config.telemetry.otlp_endpoint,
            otlp_insecure=config.telemetry.otlp_insecure,
        )

    configure_logging(
        default_level=log_level,
        enable_json_format=True,
        otlp_logger_provider=otlp_logger_provider,
    )

    os.environ["AWS_ACCESS_KEY_ID"] = config.connectors.s3.access_key
    os.environ["AWS_SECRET_ACCESS_KEY"] = config.connectors.s3.secret_key
    os.environ["AWS_DEFAULT_REGION"] = config.connectors.s3.region
    os.environ["AWS_REGION"] = config.connectors.s3.region
    os.environ["VISION_STAGING_BUCKET"] = config.connectors.s3.staging_bucket
    os.environ["ERU_SCRIBE_ENDPOINT"] = config.connectors.scribe_endpoint

    logger.info(
        "runtime_context_configured",
        system=config.name,
        service_name=effective_service_name,
    )
