"""Standalone private runtime with pooled HTTP and metadata-only OTLP telemetry."""

import asyncio
import logging
from collections.abc import Callable

import httpx
import structlog
import uvicorn
import uvloop
from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import (
    OTLPMetricExporter,
)
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (
    OTLPSpanExporter,
)
from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from galadril_scribe.contracts import ModelConfig, Settings
from galadril_scribe.runtime import Runtime, create_app
from galadril_scribe.sandbox import Sandbox


async def serve(
    *,
    runtime_factory: Callable[[Settings, httpx.AsyncClient, Sandbox], Runtime]
    | None = None,
) -> None:
    """Keep transport resources process-scoped and flush exporters on shutdown."""
    # Only an injected harness owns its model dependencies. The deployed
    # service always depends on Gateway, even when legacy variables are set.
    settings = (
        Settings()
        if runtime_factory is not None
        else Settings(
            models={
                "registry": ModelConfig(
                    provider="registry", model="scribe.generation"
                )
            },
            default_model="registry",
            openai_api_key=None,
            chatgpt_enabled=False,
            chatgpt_encryption_key=None,
            document_extraction_model=None,
            web_search_provider="gateway",
            embedding_encoders={},
        )
    )
    logging.basicConfig(level=logging.WARNING)
    structlog.configure(
        logger_factory=structlog.stdlib.LoggerFactory(),
        processors=[
            structlog.stdlib.add_log_level,
            structlog.processors.JSONRenderer(),
        ],
    )
    resource = Resource.create({"service.name": "galadril-scribe"})
    tracing = TracerProvider(resource=resource)
    tracing.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    metering = MeterProvider(
        resource=resource,
        metric_readers=[PeriodicExportingMetricReader(OTLPMetricExporter())],
    )
    trace.set_tracer_provider(tracing)
    metrics.set_meter_provider(metering)
    logging_provider = LoggerProvider(resource=resource)
    logging_provider.add_log_record_processor(
        BatchLogRecordProcessor(OTLPLogExporter())
    )
    service_logger = logging.getLogger("galadril_scribe")
    service_logger.setLevel(logging.INFO)
    service_logger.propagate = False
    service_logger.addHandler(logging.StreamHandler())
    service_logger.addHandler(
        LoggingHandler(level=logging.INFO, logger_provider=logging_provider)
    )
    try:
        async with (
            httpx.AsyncClient(
                timeout=httpx.Timeout(600, connect=10),
                limits=httpx.Limits(
                    max_connections=64, max_keepalive_connections=32
                ),
                follow_redirects=False,
                trust_env=False,
            ) as client,
            Sandbox(
                socket_path=settings.python_sandbox_socket or None,
            ) as sandbox,
        ):
            runtime = (
                Runtime(settings, client, sandbox=sandbox)
                if runtime_factory is None
                else runtime_factory(settings, client, sandbox)
            )
            app = create_app(runtime)
            server = uvicorn.Server(
                uvicorn.Config(
                    app, host=settings.host, port=settings.port, log_config=None
                )
            )
            await server.serve()
    finally:
        await asyncio.to_thread(tracing.shutdown)
        await asyncio.to_thread(metering.shutdown)
        await asyncio.to_thread(logging_provider.shutdown)


if __name__ == "__main__":
    uvloop.run(serve())
