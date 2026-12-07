"""Standalone delivery of durable Vision authorization events to SpiceDB."""

from __future__ import annotations

import argparse
import asyncio
import os
import signal
from collections.abc import Sequence
from dataclasses import dataclass
from typing import cast

import yaml
from faststream.confluent import KafkaBroker
from faststream.confluent.opentelemetry import KafkaTelemetryMiddleware
from galadril_vision.common.config import (
    KafkaConnectorConfig,
    PostgresConnectorConfig,
    SpiceDBConnectorConfig,
    TelemetryConfig,
)
from galadril_vision.connectors.authz.outbox import AuthzOutboxFlusher
from galadril_vision.connectors.authz.spicedb import SpiceDBWriter
from galadril_vision.connectors.kafka.producer import (
    BrokerPublisher,
    KafkaJsonProducer,
)
from galadril_vision.telemetry.logging import configure_logging
from galadril_vision.telemetry.tracing import (
    configure_telemetry,
    shutdown_telemetry,
)
from opentelemetry import metrics, trace
from psycopg import AsyncConnection
from psycopg.rows import TupleRow
from pydantic import BaseModel, Field
from structlog.stdlib import get_logger

logger = get_logger(__name__)

_DRAIN_SECONDS = 10.0


@dataclass(frozen=True, slots=True)
class RelaySettings:
    """Trusted connector settings used by the technical outbox process."""

    postgres: PostgresConnectorConfig
    kafka: KafkaConnectorConfig
    spicedb: SpiceDBConnectorConfig


class _MaintenanceConfig(PostgresConnectorConfig):
    # The relay never opens the application account.
    user: str = ""
    password: str = ""


class _ProducerConfig(KafkaConnectorConfig):
    # The relay produces to the DLQ and never reads a consumer group or schema.
    schema_registry: str = ""
    consumer_group: str = ""


class _RelayConnectors(BaseModel):
    postgres: _MaintenanceConfig
    kafka: _ProducerConfig
    spicedb: SpiceDBConnectorConfig
    telemetry: TelemetryConfig = Field(default_factory=TelemetryConfig)


class _RelayDocument(BaseModel):
    connectors: _RelayConnectors


def _read_connectors(path: str) -> _RelayConnectors:
    with open(path, encoding="utf-8") as stream:
        return _RelayDocument.model_validate(
            cast(object, yaml.safe_load(stream))
        ).connectors


async def _verify_maintenance(conn: AsyncConnection[TupleRow]) -> None:
    """Require the migrated outbox and its dedicated non-superuser role."""
    await conn.execute("SET search_path = pg_catalog, public")
    cursor = await conn.execute(
        """
        SELECT NOT rolsuper
            AND rolbypassrls
            AND pg_has_role(current_user, 'galadril_maintenance', 'USAGE')
            AND has_table_privilege('public.authz_outbox', 'SELECT')
            AND has_table_privilege('public.authz_outbox', 'UPDATE')
            AND has_table_privilege('public.authz_outbox', 'DELETE')
            AND NOT has_table_privilege('public.authz_outbox', 'INSERT')
        FROM pg_catalog.pg_roles
        WHERE rolname = current_user
        """
    )
    if await cursor.fetchone() != (True,):
        raise RuntimeError(
            "PostgreSQL maintenance role is invalid for the outbox"
        )


async def _drain_flusher(
    flusher: AuthzOutboxFlusher,
    conn: AsyncConnection[TupleRow],
    stop_event: asyncio.Event,
) -> None:
    worker = asyncio.create_task(
        flusher.run_forever(conn=conn, stop_event=stop_event),
        name="authz-outbox-flusher",
    )
    shutdown = asyncio.create_task(
        stop_event.wait(), name="authz-outbox-shutdown"
    )
    try:
        done, _ = await asyncio.wait(
            (worker, shutdown), return_when=asyncio.FIRST_COMPLETED
        )
        if worker in done:
            await worker
        else:
            try:
                await asyncio.wait_for(worker, timeout=_DRAIN_SECONDS)
            except TimeoutError:
                logger.warning(
                    "authz_outbox_drain_deadline", outcome="deferred"
                )
    finally:
        worker.cancel()
        shutdown.cancel()
        await asyncio.gather(worker, shutdown, return_exceptions=True)


async def run_relay(settings: RelaySettings, stop_event: asyncio.Event) -> None:
    """Publish queued writes under the outbox lease and drain on stop.

    Args:
        settings: Operator-controlled PostgreSQL, SpiceDB and Kafka settings.
        stop_event: Requests cooperative shutdown before dependencies close.

    Raises:
        ValueError: Explicit maintenance credentials are missing.
        RuntimeError: The maintenance role or migrated outbox is unavailable.
        Exception: A required dependency cannot be opened, or its owned
            background worker stops unexpectedly.
    """
    dsn = settings.postgres.maintenance_dsn
    if not dsn:
        raise ValueError(
            "Vision authorization relay requires maintenance credentials"
        )

    async with await AsyncConnection.connect(
        dsn, autocommit=True, connect_timeout=10
    ) as conn:
        await _verify_maintenance(conn)
        broker = KafkaBroker(
            settings.kafka.brokers,
            acks="all",
            enable_idempotence=True,
            middlewares=(
                KafkaTelemetryMiddleware(
                    tracer_provider=trace.get_tracer_provider(),
                    meter_provider=metrics.get_meter_provider(),
                    include_messages_counters=True,
                ),
            ),
        )
        # FastStream accepts JSON values but declares an invariant recursive dict.
        publisher = cast(BrokerPublisher, cast(object, broker))
        normalization = (
            "tenant"
            if os.getenv("APP_ENV", "production") == "development"
            else None
        )
        writer = SpiceDBWriter(
            settings.spicedb, subject_normalization_type=normalization
        )

        async with broker:
            try:
                flusher = AuthzOutboxFlusher(
                    spicedb_cfg=settings.spicedb,
                    kafka_cfg=settings.kafka,
                    dlq_producer=KafkaJsonProducer(publisher),
                    writer=writer,
                    subject_normalization_type=normalization,
                )
                logger.info("authz_outbox_relay_started")
                await _drain_flusher(flusher, conn, stop_event)
            finally:
                await writer.close()


async def _serve(settings: RelaySettings) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    signals = (signal.SIGINT, signal.SIGTERM)
    for signum in signals:
        loop.add_signal_handler(signum, stop.set)
    try:
        await run_relay(settings, stop)
    finally:
        for signum in signals:
            loop.remove_signal_handler(signum)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the standalone relay with an operator-provided Vision YAML file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config", required=True, help="trusted Vision connector YAML"
    )
    arguments = parser.parse_args(argv)
    path = cast(str, arguments.config)
    configure_logging()
    try:
        config = _read_connectors(path)
        telemetry = config.telemetry
        if telemetry.enabled:
            _, _, log_provider = configure_telemetry(
                "vision-authz-relay",
                environment=telemetry.environment,
                version=telemetry.version,
                otlp_endpoint=telemetry.otlp_endpoint,
                otlp_insecure=telemetry.otlp_insecure,
            )
            configure_logging(otlp_logger_provider=log_provider)
        asyncio.run(
            _serve(RelaySettings(config.postgres, config.kafka, config.spicedb))
        )
    except Exception as error:
        # Configuration and connector errors can carry a DSN or credential.
        logger.error(
            "authz_outbox_relay_failed", error_type=type(error).__name__
        )
        return 1
    finally:
        shutdown_telemetry()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
