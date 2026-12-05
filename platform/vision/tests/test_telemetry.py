"""Unit and integration tests for the telemetry and logging subsystem."""

import asyncio
import logging
from collections.abc import Generator
from contextlib import ExitStack
from io import StringIO
from unittest.mock import MagicMock, patch

import pytest
import structlog
from galadril_pipeline.telemetry_contract import (
    VisionOutcome,
    VisionResourceClass,
    VisionTimingPhase,
)
from galadril_vision.telemetry.context import (
    bind_pipeline_context,
    inject_trace_context,
    start_span_from_carrier,
)
from galadril_vision.telemetry.logging import (
    EventSchemaFilter,
    EventSchemaProcessor,
    OTLPContextProcessor,
    configure_logging,
)
from galadril_vision.telemetry.metrics import PipelineMetrics
from galadril_vision.telemetry.tracing import (
    InstrumentRegistry,
    TelemetryManager,
    instrument,
    shutdown_telemetry,
)
from opentelemetry import metrics, trace
from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics._internal.point import (
    HistogramDataPoint,
    NumberDataPoint,
)
from opentelemetry.sdk.metrics.export import (
    ConsoleMetricExporter,
    InMemoryMetricReader,
)
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.sdk.trace.sampling import Decision
from structlog.stdlib import get_logger


@pytest.mark.parametrize(
    ("sampler_name", "ratio", "expected"),
    [
        ("always_on", "0", Decision.RECORD_AND_SAMPLE),
        ("parentbased_traceidratio", "0", Decision.DROP),
    ],
)
def test_configure_installs_the_environment_sampler(
    monkeypatch: pytest.MonkeyPatch,
    sampler_name: str,
    ratio: str,
    expected: Decision,
) -> None:
    """Checks the decision of the tracer configured for a production process."""
    monkeypatch.setenv("OTEL_TRACES_SAMPLER", sampler_name)
    monkeypatch.setenv("OTEL_TRACES_SAMPLER_ARG", ratio)
    manager = TelemetryManager()
    with (
        patch("opentelemetry.trace.set_tracer_provider"),
        patch("opentelemetry.metrics.set_meter_provider"),
        patch("opentelemetry._logs.set_logger_provider"),
        patch("galadril_vision.telemetry.tracing.SystemMetricsInstrumentor"),
        patch(
            "opentelemetry.exporter.otlp.proto.grpc.trace_exporter.OTLPSpanExporter",
            return_value=InMemorySpanExporter(),
        ),
        patch(
            "opentelemetry.exporter.otlp.proto.grpc.metric_exporter.OTLPMetricExporter",
            return_value=ConsoleMetricExporter(out=StringIO()),
        ),
        patch(
            "opentelemetry.exporter.otlp.proto.grpc._log_exporter.OTLPLogExporter",
            return_value=InMemoryLogRecordExporter(),
        ),
    ):
        try:
            tracer_provider, _, _ = manager.configure("vision")
            assert tracer_provider is not None
            result = tracer_provider.sampler.should_sample(
                parent_context=None, trace_id=1, name="pipeline"
            )
            assert result.decision is expected
        finally:
            manager.shutdown()


@pytest.fixture(autouse=True)
def reset_telemetry_globals() -> Generator[None, None, None]:
    """Releases test process telemetry and clears its cached instruments."""
    yield

    shutdown_telemetry()
    structlog.contextvars.clear_contextvars()


@pytest.fixture
def memory_telemetry(
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[InMemorySpanExporter, InMemoryMetricReader], None, None]:
    """Sets up a pure in-memory OpenTelemetry environment for strict assertions."""
    with ExitStack() as cleanup:
        tracer_provider = TracerProvider(shutdown_on_exit=False)
        cleanup.callback(tracer_provider.shutdown)
        span_exporter = InMemorySpanExporter()
        tracer_provider.add_span_processor(SimpleSpanProcessor(span_exporter))
        monkeypatch.setattr(trace, "get_tracer", tracer_provider.get_tracer)

        metric_reader = InMemoryMetricReader()
        meter_provider = MeterProvider(
            metric_readers=[metric_reader], shutdown_on_exit=False
        )
        cleanup.callback(meter_provider.shutdown)
        monkeypatch.setattr(metrics, "get_meter", meter_provider.get_meter)

        yield span_exporter, metric_reader


def test_otlp_context_processor_injects_valid_trace_context(
    memory_telemetry: tuple[InMemorySpanExporter, InMemoryMetricReader],
) -> None:
    """Verifies that OTLPContextProcessor correctly extracts and injects active trace/span IDs."""
    processor = OTLPContextProcessor()
    event_dict: structlog.types.EventDict = {"event": "test_log"}

    # No active span.
    processed = processor(None, "info", dict(event_dict))
    assert "trace_id" not in processed
    assert "span_id" not in processed

    # Active and valid span.
    tracer = trace.get_tracer("test.tracer")
    with tracer.start_as_current_span("active_span") as span:
        processed_with_span = processor(None, "info", dict(event_dict))
        ctx = span.get_span_context()

        assert processed_with_span["trace_id"] == f"{ctx.trace_id:032x}"
        assert processed_with_span["span_id"] == f"{ctx.span_id:016x}"


def test_configure_logging_idempotency() -> None:
    """Keeps one primary handler and one dedicated startup handler."""
    root_logger = logging.getLogger()
    configure_logging(default_level="DEBUG", enable_json_format=True)
    assert len(root_logger.handlers) == 2
    assert isinstance(root_logger.handlers[0], logging.NullHandler)

    mock_provider = MagicMock()
    configure_logging(default_level="INFO", otlp_logger_provider=mock_provider)
    assert len(root_logger.handlers) == 2
    assert not isinstance(root_logger.handlers[0], logging.NullHandler)


def test_vision_startup_state_survives_without_otlp(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging()
    startup = get_logger("vision.startup.test")
    startup.warning("pipeline_publication_pending")
    startup.warning("unrelated_event", reason="protected value")
    assert capsys.readouterr().err.splitlines() == [
        '{"event.name":"pipeline.publication.pending"}'
    ]


def test_event_schema_normalizes_structlog_and_standard_records() -> None:
    """Enforces lowercase dot identifiers and explanatory event text."""
    processed = EventSchemaProcessor()(
        None,
        "info",
        {"event": "Ray_Actor_Task_Started", "Custom_Key": "value"},
    )
    assert processed["event.name"] == "ray.actor.task.started"
    assert processed["event"] == "ray actor task started"
    assert processed["custom_key"] == "value"

    record = logging.makeLogRecord(
        {"msg": "FastStream app starting...", "args": (), "Custom_Key": 7}
    )
    assert EventSchemaFilter().filter(record)
    assert record.msg == "faststream app starting"
    assert record.__dict__["event.name"] == "faststream.app.starting"
    assert record.__dict__["custom_key"] == 7


def test_instrument_registry_caching_and_validation(
    memory_telemetry: tuple[InMemorySpanExporter, InMemoryMetricReader],
) -> None:
    """Validates thread-safe caching, reuse of instruments, and rejection of invalid types."""
    registry = InstrumentRegistry()

    counter1 = registry.get_instrument(
        "counter", "test_counter", "A test counter"
    )
    assert counter1 is not None

    counter2 = registry.get_instrument(
        "counter", "test_counter", "A test counter"
    )
    assert counter1 is counter2

    histogram = registry.get_instrument(
        "histogram", "test_histo", "A test histogram", unit="s"
    )
    assert histogram is not None

    with pytest.raises(ValueError, match="Unsupported instrument type"):
        registry.get_instrument("invalid_type", "bad_metric", "Should fail")


def test_telemetry_manager_lifecycle() -> None:
    """Tests the configuration, state tracking, and clean shutdown of the TelemetryManager."""
    manager = TelemetryManager()
    assert manager.state_version == 0

    with patch.object(manager, "_setup_otlp_pipeline") as setup:
        t_prov, m_prov, l_prov = manager.configure(
            service_name="test-service",
            environment="test",
            version="0.0.1",
            otlp_endpoint="http://collector:4317",
            otlp_insecure=True,
        )
    setup.assert_called_once()
    assert manager.state_version == 1
    assert t_prov is None
    assert m_prov is None
    assert l_prov is None

    t_prov2, _, _ = manager.configure("test-service")
    assert manager.state_version == 1
    assert t_prov2 is None

    manager.force_flush()

    manager.shutdown()
    assert manager.state_version == 2

    with pytest.raises(RuntimeError, match="Telemetry manager is shut down"):
        manager.configure("test-service")


@pytest.mark.parametrize(
    "failing_resource", ["system", "tracer", "meter", "logger"]
)
def test_telemetry_shutdown_releases_every_provider_when_one_fails(
    monkeypatch: pytest.MonkeyPatch, failing_resource: str
) -> None:
    """Releases the remaining exporters even when an SDK cleanup fails."""
    manager = TelemetryManager()
    released: list[str] = []

    def release(name: str) -> None:
        released.append(name)
        if name == failing_resource:
            raise RuntimeError("fixture cleanup failed")

    class SystemMetrics:
        def uninstrument(self) -> None:
            release("system")

    class Provider:
        def __init__(self, name: str) -> None:
            self.name = name

        def shutdown(self) -> None:
            release(self.name)

    monkeypatch.setattr(manager, "_system_metrics", SystemMetrics())
    for name in ("tracer", "meter", "logger"):
        monkeypatch.setattr(manager, f"_{name}_provider", Provider(name))

    manager.shutdown()

    assert released == ["system", "tracer", "meter", "logger"]
    assert manager.state_version == 1
    with pytest.raises(RuntimeError, match="Telemetry manager is shut down"):
        manager.configure("test-service")


def test_console_export_is_rejected() -> None:
    """Prevents accidental synchronous or non-OTLP telemetry pipelines."""
    manager = TelemetryManager()
    with pytest.raises(ValueError, match="console telemetry export"):
        manager.configure("test-service", otlp_endpoint="console")


def test_telemetry_resource_uses_the_registered_environment_key() -> None:
    """Keeps the producer aligned with the collector's environment dimension."""
    manager = TelemetryManager()
    resources: list[Resource] = []

    def capture(
        resource: Resource, _endpoint: str | None, _insecure: bool
    ) -> None:
        resources.append(resource)

    with patch.object(manager, "_setup_otlp_pipeline", side_effect=capture):
        manager.configure("test-service", environment=" Test ")

    (resource,) = resources
    assert resource.attributes.get("deployment.environment.name") == "test"


def test_sync_instrument_decorator_success(
    memory_telemetry: tuple[InMemorySpanExporter, InMemoryMetricReader],
) -> None:
    """Ensures synchronous @instrument produces spans and increments success metrics."""
    span_exporter, metric_reader = memory_telemetry

    @instrument(span_name="custom_sync_span")
    def compute_sync(x: int, y: int) -> int:
        return x + y

    result = compute_sync(10, 32)
    assert result == 42

    spans = span_exporter.get_finished_spans()
    assert len(spans) == 1
    assert spans[0].name == "custom_sync_span"
    assert spans[0].status.is_ok

    metrics_data = metric_reader.get_metrics_data()
    assert metrics_data is not None

    resource_metrics = metrics_data.resource_metrics
    assert len(resource_metrics) > 0

    metric_names = [
        metric.name
        for rm in resource_metrics
        for sm in rm.scope_metrics
        for metric in sm.metrics
    ]
    assert "pipeline_udf_executions_total" in metric_names
    assert "pipeline_udf_duration_seconds" in metric_names


def test_sync_instrument_decorator_failure(
    memory_telemetry: tuple[InMemorySpanExporter, InMemoryMetricReader],
) -> None:
    """Ensures synchronous @instrument records exceptions inside spans and routes to failure metrics."""
    span_exporter, metric_reader = memory_telemetry

    @instrument()
    def failing_sync() -> None:
        raise ValueError("Simulated computation crash")

    with pytest.raises(ValueError, match="Simulated computation crash"):
        failing_sync()

    spans = span_exporter.get_finished_spans()
    assert len(spans) == 1
    assert spans[0].name == "failing_sync"
    assert spans[0].status.status_code == trace.StatusCode.ERROR
    assert len(spans[0].events) == 1
    assert spans[0].events[0].name == "exception"

    metrics_data = metric_reader.get_metrics_data()
    assert metrics_data is not None

    metric_names = [
        metric.name
        for rm in metrics_data.resource_metrics
        for sm in rm.scope_metrics
        for metric in sm.metrics
    ]
    assert "pipeline_udf_failures_total" in metric_names


@pytest.mark.anyio
async def test_async_instrument_decorator_success(
    memory_telemetry: tuple[InMemorySpanExporter, InMemoryMetricReader],
) -> None:
    """Ensures asynchronous @instrument creates spans and updates metrics properly."""
    span_exporter, _ = memory_telemetry

    @instrument(span_name="custom_async_span")
    async def compute_async() -> str:
        await asyncio.sleep(0.001)
        return "done"

    result = await compute_async()
    assert result == "done"

    spans = span_exporter.get_finished_spans()
    assert len(spans) == 1
    assert spans[0].name == "custom_async_span"
    assert spans[0].status.is_ok


@pytest.mark.anyio
async def test_async_instrument_decorator_failure(
    memory_telemetry: tuple[InMemorySpanExporter, InMemoryMetricReader],
) -> None:
    """Ensures asynchronous @instrument logs and increments error counters on failure."""
    span_exporter, _ = memory_telemetry

    @instrument()
    async def failing_async() -> None:
        await asyncio.sleep(0.001)
        raise RuntimeError("Async node fault")

    with pytest.raises(RuntimeError, match="Async node fault"):
        await failing_async()

    spans = span_exporter.get_finished_spans()
    assert len(spans) == 1
    assert spans[0].name == "failing_async"
    assert spans[0].status.status_code == trace.StatusCode.ERROR


def test_decorator_span_linking_from_context(
    memory_telemetry: tuple[InMemorySpanExporter, InMemoryMetricReader],
) -> None:
    """Validates that trace_parents passed in kwargs are extracted and registered as standard OTel Span Links."""
    span_exporter, _ = memory_telemetry

    fake_trace_id = "4bf92f3577b34da6a3ce929d0e0e4736"
    fake_span_id = "00f067aa0ba902b7"
    valid_w3c_traceparent = f"00-{fake_trace_id}-{fake_span_id}-01"

    @instrument()
    def process_with_links(**kwargs: object) -> None:
        pass

    process_with_links(trace_parents=[valid_w3c_traceparent])

    spans = span_exporter.get_finished_spans()
    assert len(spans) == 1

    assert len(spans[0].links) == 1
    linked_span_context = spans[0].links[0].context
    assert f"{linked_span_context.trace_id:032x}" == fake_trace_id
    assert f"{linked_span_context.span_id:016x}" == fake_span_id


def test_ray_carrier_preserves_trace_id_across_remote_span(
    memory_telemetry: tuple[InMemorySpanExporter, InMemoryMetricReader],
) -> None:
    """Verifies explicit Ray propagation creates a child in the same trace."""
    span_exporter, _ = memory_telemetry
    tracer = trace.get_tracer("test.dispatcher")

    with tracer.start_as_current_span("faststream.consume") as parent:
        carrier = inject_trace_context()
        parent_trace_id = parent.get_span_context().trace_id

    with start_span_from_carrier("ray.actor.execute", carrier) as child:
        child_trace_id = child.get_span_context().trace_id

    spans = span_exporter.get_finished_spans()
    actor_span = next(
        span for span in spans if span.name == "ray.actor.execute"
    )
    assert child_trace_id == parent_trace_id
    assert actor_span.parent is not None
    assert actor_span.parent.span_id == parent.get_span_context().span_id


def test_log_context_contains_payload_coordinates(
    memory_telemetry: tuple[InMemorySpanExporter, InMemoryMetricReader],
) -> None:
    """Ensures logs can identify the active entity and pipeline step."""
    del memory_telemetry
    with bind_pipeline_context(
        pipeline="vision", step="infer", entity_id="entity-7"
    ):
        merged = structlog.contextvars.merge_contextvars(
            None, "info", {"event": "processing"}
        )

    assert merged["pipeline"] == "vision"
    assert merged["step"] == "infer"
    assert merged["entity_id"] == "entity-7"


def test_pipeline_metrics_export_throughput_latency_and_active_ray(
    memory_telemetry: tuple[InMemorySpanExporter, InMemoryMetricReader],
) -> None:
    """Checks all required OTLP instruments and bounded dimensions."""
    _, metric_reader = memory_telemetry
    instruments = PipelineMetrics()

    instruments.ray_task_started(VisionResourceClass.GPU)
    instruments.ray_task_completed(
        VisionResourceClass.GPU, VisionOutcome.COMPLETED
    )
    instruments.message_completed(
        outcome=VisionOutcome.COMPLETED, duration_seconds=0.25
    )

    instruments.phase_completed(
        phase=VisionTimingPhase.SERIALIZATION,
        resource_class=VisionResourceClass.GPU,
        duration_seconds=0.005,
    )

    metric_data = metric_reader.get_metrics_data()
    assert metric_data is not None
    exported = {
        metric.name: metric
        for resource in metric_data.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
    }
    assert set(exported) >= {
        "galadril.vision.step.messages",
        "galadril.vision.step.duration",
        "galadril.vision.task.completed",
        "galadril.vision.task.active",
    }

    duration = exported["galadril.vision.step.duration"].data.data_points[0]
    assert isinstance(duration, HistogramDataPoint)
    assert 0.25 in duration.explicit_bounds
    assert 120 in duration.explicit_bounds

    phase_metric = exported["galadril.vision.phase.duration"]
    assert phase_metric.unit == "s"
    phase_points = phase_metric.data.data_points
    assert len(phase_points) == 1
    assert dict(phase_points[0].attributes or {}) == {
        "galadril.vision.timing_phase": "serialization",
        "galadril.vision.resource_class": "gpu",
    }

    active = exported["galadril.vision.task.active"].data.data_points
    assert len(active) == 1
    active_point = active[0]
    assert isinstance(active_point, NumberDataPoint)
    assert active_point.value == 0
    assert dict(active_point.attributes or {}) == {
        "galadril.vision.resource_class": "gpu",
    }


@pytest.fixture
def anyio_backend() -> str:
    """Runs async contracts on the production asyncio backend."""
    return "asyncio"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
