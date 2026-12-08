"""Validates the OTLP emitted by the production Vision contract adapters."""

import asyncio
import shutil
import subprocess
import sys
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen
from uuid import uuid4

from galadril_ontology import GolBlockContract, GolRequest
from galadril_pipeline.config import PipelineStep, StepType
from galadril_pipeline.events import PipelineCommand, ResourceClass
from galadril_pipeline.telemetry_contract import (
    SPAN_VISION_STEP_EXECUTE,
    ErrorCode,
    VisionPhase,
    vision_step_execute_attributes,
)
from galadril_vision.application.errors import (
    CommandProcessingError,
    execution_failure,
)
from galadril_vision.application.execution import execute_bound_step
from galadril_vision.telemetry.context import (
    bind_pipeline_context,
    start_span_from_carrier,
)
from galadril_vision.telemetry.failures import record_failure
from galadril_vision.telemetry.metrics import PipelineMetrics
from opentelemetry import metrics, trace
from opentelemetry._logs import set_logger_provider
from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import (
    OTLPMetricExporter,
)
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (
    OTLPSpanExporter,
)
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import SimpleLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.trace import SpanKind
from pydantic import BaseModel, JsonValue

_PRIVATE_VALUE = "private test receipt under no export"


class FixtureRuntime:
    """Binds the admitted source without contacting a remote fixture."""

    @asynccontextmanager
    async def bind(
        self,
        request: GolRequest,
        contract: GolBlockContract,
        *,
        admission: str | None,
    ) -> AsyncGenerator[None]:
        assert request.tenant_id == "fixture"
        assert admission == "fixture-admission"
        yield


async def reject(
    command: PipelineCommand, step: PipelineStep
) -> dict[str, JsonValue]:
    """Fails a bound scientific step with private context."""
    raise CommandProcessingError(
        _PRIVATE_VALUE,
        code=ErrorCode.ACCESS_DENIED,
        phase=VisionPhase.HANDLER,
    )


class SignalName(BaseModel):
    """Identifies the semantic convention matched by Weaver."""

    signal: str


class MatchResult(BaseModel):
    """Carries the semantic convention selected for an observed signal."""

    match_info: SignalName


class SpanStatus(BaseModel):
    """Carries Weaver's normalized outcome for the exported span."""

    code: str


class SpanSample(BaseModel):
    """Projects the span identity, outcome and matching result."""

    name: str
    trace_id: str
    span_id: str
    status: SpanStatus
    live_check_result: MatchResult


class LogSample(BaseModel):
    """Projects the event name and the context from the originating span."""

    event_name: str
    trace_id: str
    span_id: str


class MetricSample(BaseModel):
    """Identifies an exported metric by its canonical name."""

    name: str


class ResourceAttribute(BaseModel):
    """Carries one attribute in Weaver's resource report."""

    name: str
    value: JsonValue


class ResourceSample(BaseModel):
    """Carries resource identity shared by spans, logs and metrics."""

    attributes: list[ResourceAttribute]


class Sample(BaseModel):
    """Reads the signals and resources relevant to the live check."""

    span: SpanSample | None = None
    log: LogSample | None = None
    metric: MetricSample | None = None
    resource: ResourceSample | None = None


def assert_contract(report: str, occurrence: str) -> None:
    """Checks resource identity, signal correlation and private data omission."""
    samples = [
        Sample.model_validate_json(line, strict=True)
        for line in report.splitlines()
        if line.startswith("{")
    ]
    (span,) = (sample.span for sample in samples if sample.span is not None)
    (log,) = (sample.log for sample in samples if sample.log is not None)
    resources = [
        sample.resource for sample in samples if sample.resource is not None
    ]

    assert resources
    assert all(
        any(
            attr.name == "service.name" and attr.value == "galadril-vision"
            for attr in resource.attributes
        )
        for resource in resources
    )
    assert span.name == "galadril.vision.step.execute"
    assert span.live_check_result.match_info.signal == span.name
    assert span.status.code == "error"
    assert span.trace_id == log.trace_id
    assert span.span_id == log.span_id
    assert log.event_name == "galadril.vision.step.failed"
    assert occurrence in report
    assert any(
        sample.metric is not None
        and sample.metric.name == "galadril.vision.task.active"
        for sample in samples
    )
    assert _PRIVATE_VALUE not in report


def emit(endpoint: str) -> str:
    """Exports a bound step error and scheduler metrics through OTLP gRPC."""
    resource = Resource({"service.name": "galadril-vision"})
    logger = LoggerProvider(resource=resource, shutdown_on_exit=False)
    logger.add_log_record_processor(
        SimpleLogRecordProcessor(
            OTLPLogExporter(endpoint=endpoint, insecure=True, timeout=3)
        )
    )
    tracer = TracerProvider(resource=resource, shutdown_on_exit=False)
    tracer.add_span_processor(
        SimpleSpanProcessor(
            OTLPSpanExporter(endpoint=endpoint, insecure=True, timeout=3)
        )
    )
    meter = MeterProvider(
        resource=resource,
        metric_readers=[
            PeriodicExportingMetricReader(
                OTLPMetricExporter(endpoint=endpoint, insecure=True, timeout=3)
            )
        ],
        shutdown_on_exit=False,
    )
    set_logger_provider(logger)
    trace.set_tracer_provider(tracer)
    metrics.set_meter_provider(meter)
    try:
        command = PipelineCommand(
            correlation_id=uuid4(),
            tenant_id="fixture",
            pipeline=_PRIVATE_VALUE,
            entity_id=_PRIVATE_VALUE,
            step="infer",
            step_type=StepType.INFERENCE,
            resource_class=ResourceClass.GPU,
            admission="fixture-admission",
            payload={
                "record": {"storage_path": "s3://lake/fixture/raw/object"}
            },
        )
        step = PipelineStep.model_validate(
            {
                "step": "infer",
                "type": "inference",
                "input_from": ["raw"],
                "model": "fixture",
            }
        )
        with (
            start_span_from_carrier(
                SPAN_VISION_STEP_EXECUTE,
                {},
                kind=SpanKind.CONSUMER,
                attributes=vision_step_execute_attributes(
                    messaging_message_id=str(command.event_id),
                    pipeline_attempt=command.attempt,
                    vision_resource_class=command.resource_class,
                ),
            ) as span,
            bind_pipeline_context(
                pipeline=command.pipeline,
                step=command.step,
                entity_id=command.entity_id,
            ),
        ):
            try:
                asyncio.run(
                    execute_bound_step(
                        command,
                        step=step,
                        invoke=reject,
                        ontology=FixtureRuntime(),
                        pipeline_id="fixture-pipeline",
                        revision_id="a" * 32,
                    )
                )
            except CommandProcessingError as error:
                failure = execution_failure(error, VisionPhase.EXECUTE)
                record_failure(command, failure, failure.phase, span=span)
            else:
                raise AssertionError("Expected the bound step to fail")
        assert failure.code is ErrorCode.ACCESS_DENIED
        instruments = PipelineMetrics()
        instruments.ray_task_started(ResourceClass.GPU)
        assert meter.force_flush(), "exporting the Vision metrics timed out"
        return str(failure.occurrence_id)
    finally:
        meter.shutdown()
        tracer.shutdown()
        logger.shutdown()


def wait_for_receiver(
    process: subprocess.Popen[bytes], startup: Path
) -> tuple[str, str]:
    """Discovers OS-assigned endpoints without fixed test ports."""
    deadline = time.monotonic() + 15
    while process.poll() is None and time.monotonic() < deadline:
        lines = startup.read_text().splitlines()
        grpc_endpoint = next(
            (
                line.rsplit(" ", 1)[-1]
                for line in lines
                if "OTLP gRPC listener started on " in line
            ),
            "",
        )
        admin_stop = next(
            (
                line.rsplit(" ", 1)[-1]
                for line in lines
                if "or POST to http://" in line and line.endswith("/stop")
            ),
            "",
        )
        if grpc_endpoint and admin_stop:
            return grpc_endpoint, admin_stop
        time.sleep(0.05)
    raise AssertionError(f"Weaver did not start:\n{startup.read_text()}")


def main(weaver: Path, manifest: Path, upstream: Path, config: Path) -> None:
    """Runs Weaver against OTLP data from the Vision contract adapters."""
    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        shutil.copytree(upstream.parent, root / "semconv")
        shutil.copytree(manifest.parent, root / "registry")
        startup = root / "weaver.log"
        with (
            startup.open("wb") as output,
            subprocess.Popen(
                [
                    str(weaver),
                    "registry",
                    "live-check",
                    "--v2",
                    "--config",
                    str(config),
                    "-r",
                    "registry",
                    "--otlp-grpc-address",
                    "127.0.0.1",
                    "--otlp-grpc-port",
                    "0",
                    "--admin-port",
                    "0",
                    "--inactivity-timeout",
                    "20",
                    "--fail-on",
                    "violation",
                    "--format",
                    "jsonl",
                ],
                cwd=root,
                stdout=output,
                stderr=subprocess.STDOUT,
            ) as process,
        ):
            try:
                endpoint, stop = wait_for_receiver(process, startup)
                occurrence = emit(endpoint)
                with urlopen(Request(stop, method="POST"), timeout=3):
                    pass
                exit_code = process.wait(timeout=15)
                report = startup.read_text()
                assert exit_code == 0, report
                assert_contract(report, occurrence)
            finally:
                if process.poll() is None:
                    process.kill()


if __name__ == "__main__":
    main(*(Path(argument).absolute() for argument in sys.argv[1:]))
