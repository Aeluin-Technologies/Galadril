"""Unit tests for FastStream-independent ingress and command handlers."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Never
from unittest.mock import Mock
from uuid import UUID, uuid4, uuid5

import pytest
from galadril_ontology import (
    GolDenied,
    GolLease,
    GolRequest,
    GolRuntimeManager,
    GolUnavailable,
)
from galadril_pipeline.config import (
    PipelineConfig,
    PipelineOrigin,
    PipelineStep,
    RetryPolicy,
    Source,
    StepParams,
    StepType,
)
from galadril_pipeline.events import (
    EventStatus,
    Failure,
    LineageEvent,
    PipelineCommand,
    ResourceClass,
    StepResult,
)
from galadril_pipeline.routing import PipelineRouteTable, RouteCompilationError
from galadril_pipeline.telemetry_contract import ErrorCode, VisionPhase
from galadril_vision.application.errors import CommandProcessingError
from galadril_vision.common.config import PipelineStepConfig, VisionConfig
from galadril_vision.common.schemas import CanonicalRecord, ObservationLineage
from galadril_vision.pipeline.ledger import (
    ExecutionClaim,
    MemoryExecutionLedger,
)
from galadril_vision.streaming.handlers import (
    AvroEnvelope,
    CommandHandler,
    IngressHandler,
)
from galadril_vision.streaming.security import GatewayPublicationGate
from galadril_vision.streaming.topics import TopicLayout
from galadril_vision.telemetry.metrics import PipelineMetrics


@pytest.fixture
def anyio_backend() -> str:
    """Runs async handler contracts on the production asyncio backend."""
    return "asyncio"


@dataclass(frozen=True, slots=True)
class _Published:
    message: object
    topic: str
    key: bytes | str | None


class _Publisher:
    """Captures confirmed broker writes in publication order."""

    def __init__(self) -> None:
        self.items: list[_Published] = []

    async def publish(
        self,
        message: object,
        topic: str,
        *,
        key: bytes | str | None = None,
        headers: dict[str, str] | None = None,
        correlation_id: str | None = None,
        no_confirm: bool = False,
    ) -> object:
        del headers, correlation_id
        assert no_confirm is False
        item = _Published(message, topic, key)
        self.items.append(item)
        return item


class _Dispatcher:
    """Returns deterministic actor results and counts real executions."""

    def __init__(self, error: Exception | None = None) -> None:
        self.calls = 0
        self.error = error

    async def dispatch(self, command: PipelineCommand) -> StepResult:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return StepResult(
            correlation_id=command.correlation_id,
            causation_id=command.event_id,
            tenant_id=command.tenant_id,
            admission=command.admission,
            entity_id=command.entity_id,
            pipeline=command.pipeline,
            command_id=command.event_id,
            step=command.step,
            step_type=command.step_type,
            resource_class=command.resource_class,
            status=EventStatus.COMPLETED,
            duration_seconds=0.01,
            output={"record": {"record_id": "record-1"}, "data": {"ok": True}},
        )


def _pipeline(max_retries: int = 0) -> PipelineConfig:
    """Creates a two-step event route with configurable bounded retries."""
    return PipelineConfig(
        name="vision",
        sources=[
            Source(
                id="image_source",
                topic="raw",
                match_pattern=".*",
                schema_path="image.avsc",
            )
        ],
        pipeline=[
            PipelineStep(
                step="infer",
                type=StepType.INFERENCE,
                model="models.Face",
                input_from=["image_source"],
                params=StepParams(
                    retry_policy=RetryPolicy(max_retries=max_retries)
                ),
            ),
            PipelineStep(
                step="sink",
                type=StepType.SINK,
                input_from=["infer"],
            ),
        ],
    )


def _envelope(topic: str = "raw") -> AvroEnvelope:
    """Builds a valid deserialized source message."""
    return AvroEnvelope(
        source_id="image_source",
        topic=topic,
        tenant_id="tenant-1",
        pipeline_id="vision",
        revision_id="revision-1",
        payload={
            "id": "record-1",
            "timestamp": 1_700_000_000_000,
            "ingested_at": 1_700_000_000_100,
            "storage_path": "s3://raw/tenant-1/source/object",
            "source": "camera-1",
            "authz": {
                "tenant_id": "tenant-1",
                "gol_admission": "opaque-server-handle",
                "source_principal": "service:intake",
                "execution_identity": "service:intake",
                "authentication_provenance": "https://issuer.example",
                "delegation_id": "delegation-test",
                "requested_permission": "materialize",
                "requested_resource": "raw:tenant-1/source/object",
                "tuples": [
                    {
                        "resource": "raw:tenant-1/source/object",
                        "relation": "parent",
                        "subject": "tenant:tenant-1",
                    }
                ],
            },
            "mime_type": "image/jpeg",
        },
    )


@pytest.mark.anyio
async def test_ingress_commands_preserve_intake_lineage_context() -> None:
    """Release lineage without putting the admission handle on the broker."""
    gate = _PublicationGate()
    handler = IngressHandler(
        pipeline="vision",
        routes=PipelineRouteTable(_pipeline()),
        publisher=_Publisher(),
        topics=TopicLayout(),
        metrics=PipelineMetrics(),
        publication_gate=gate,
    )
    correlation_id = UUID("8a445b78-e6d5-57c0-98c4-cf2851ad25bc")
    record = CanonicalRecord(
        record_id="obs-1",
        admission="server-admission",
        tenant_id="tenant-1",
        source="camera-east",
        input_type="image",
        concurrent_group_id="capture-1",
        lineage=ObservationLineage(
            ingestion_id="ing-1",
            trace_id="4bf92f3577b34da6a3ce929d0e0e4736",
            span_id="00f067aa0ba902b7",
            source_event_id="s3:ObjectCreated:Put",
            correlation_id=str(correlation_id),
            schema_version="3.0.0",
            idempotency_key="obs-1",
        ),
    )

    (command,) = await handler.handle_record(
        _envelope(topic="vision.silver"), record
    )

    assert gate.admissions[0] == "server-admission"
    assert command.admission is None
    payload = command.payload["record"]
    assert isinstance(payload, dict)
    assert "admission" not in payload
    assert "admission" not in command.attributes
    assert command.correlation_id == uuid5(correlation_id, "image_source:obs-1")
    assert command.attributes["source_correlation_id"] == str(correlation_id)
    assert command.attributes["ingestion_id"] == "ing-1"
    assert command.attributes["input_type"] == "image"
    assert command.attributes["source_topic"] == "vision.silver"
    assert command.attributes["trace_id"] == "4bf92f3577b34da6a3ce929d0e0e4736"


@pytest.mark.anyio
async def test_ingress_rows_from_one_object_have_distinct_command_ids() -> None:
    """One CSV object may yield many independently idempotent observations."""
    handler = IngressHandler(
        pipeline="vision",
        routes=PipelineRouteTable(_pipeline()),
        publisher=_Publisher(),
        topics=TopicLayout(),
        metrics=PipelineMetrics(),
        publication_gate=_PublicationGate(),
    )
    source_id = "8a445b78-e6d5-57c0-98c4-cf2851ad25bc"

    def record(observation_id: str) -> CanonicalRecord:
        return CanonicalRecord(
            record_id=observation_id,
            tenant_id="tenant-1",
            lineage=ObservationLineage(
                ingestion_id="ing-1",
                trace_id="4bf92f3577b34da6a3ce929d0e0e4736",
                span_id="00f067aa0ba902b7",
                source_event_id="s3:ObjectCreated:Put",
                correlation_id=source_id,
                schema_version="3.0.0",
                idempotency_key=observation_id,
            ),
        )

    envelope = _envelope()
    (first,) = await handler.handle_record(envelope, record("row-0"))
    (second,) = await handler.handle_record(envelope, record("row-1"))
    (replay,) = await handler.handle_record(envelope, record("row-0"))

    assert first.correlation_id != second.correlation_id
    assert first.event_id != second.event_id
    assert first.event_id == replay.event_id
    assert first.attributes["source_correlation_id"] == source_id
    assert second.attributes["source_correlation_id"] == source_id


@pytest.mark.anyio
async def test_ingress_does_not_acknowledge_a_denied_publication() -> None:
    """A denied handoff remains eligible for redelivery under live authority."""
    publisher = _Publisher()
    gate = _PublicationGate()
    gate.allowed = False
    handler = IngressHandler(
        pipeline="vision",
        routes=PipelineRouteTable(_pipeline()),
        publisher=publisher,
        topics=TopicLayout(),
        metrics=PipelineMetrics(),
        publication_gate=gate,
    )
    envelope = _envelope()
    with pytest.raises(GolDenied):
        await handler.handle(envelope)
    assert publisher.items == []

    gate.allowed = True
    commands = await handler.handle(envelope)
    assert len(commands) == 1
    assert commands[0].lineage is not None


@pytest.mark.anyio
async def test_ingress_validates_and_publishes_deterministic_entry_command() -> (
    None
):
    """Ensures raw replays produce the same command identity and confirmed topics."""
    publisher = _Publisher()
    routes = PipelineRouteTable(_pipeline())
    handler = IngressHandler(
        pipeline="vision",
        routes=routes,
        publisher=publisher,
        topics=TopicLayout(),
        metrics=PipelineMetrics(),
        publication_gate=_PublicationGate(),
    )

    first = await handler.handle(_envelope())
    second = await handler.handle(_envelope())

    assert first[0].event_id == second[0].event_id
    record = first[0].payload["record"]
    assert isinstance(record, dict)
    assert record["tenant_id"] == "tenant-1"
    assert publisher.items[0].topic == TopicLayout().commands_gpu
    entry = PipelineCommand.model_validate(publisher.items[0].message)
    assert entry.admission is None
    assert entry.lineage == f"lineage:{entry.step}:{entry.event_id}"
    assert publisher.items[1].topic == TopicLayout().lineage


@pytest.mark.anyio
async def test_pipeline_identity_separates_shared_ingress_command_ids() -> None:
    """The same tenant record can fan out without command ID collisions."""
    record = CanonicalRecord(
        record_id="record-1",
        tenant_id="tenant-1",
        source="image_source",
        input_type="image",
    )
    first_route = IngressHandler(
        pipeline="tenant-1/first/revision-a",
        tenant_id="tenant-1",
        routes=PipelineRouteTable(_pipeline()),
        publisher=_Publisher(),
        topics=TopicLayout(),
        metrics=PipelineMetrics(),
        publication_gate=_PublicationGate(),
    )
    second_route = IngressHandler(
        pipeline="tenant-1/second/revision-b",
        tenant_id="tenant-1",
        routes=PipelineRouteTable(_pipeline()),
        publisher=_Publisher(),
        topics=TopicLayout(),
        metrics=PipelineMetrics(),
        publication_gate=_PublicationGate(),
    )

    envelope = _envelope()
    (first,) = await first_route.handle_record(envelope, record)
    (second,) = await second_route.handle_record(envelope, record)
    assert first.event_id != second.event_id


@pytest.mark.anyio
async def test_invalid_ingress_records_no_raw_quarantine_payload() -> None:
    """Malformed inputs have no authenticated release route for error metadata."""
    publisher = _Publisher()
    handler = IngressHandler(
        pipeline="vision",
        routes=PipelineRouteTable(_pipeline()),
        publisher=publisher,
        topics=TopicLayout(),
        metrics=PipelineMetrics(),
        publication_gate=_PublicationGate(),
    )
    invalid = _envelope().model_copy(
        update={"payload": {"id": "record-1", "source": "camera"}}
    )

    commands = await handler.handle(invalid)

    assert commands == ()
    assert publisher.items == []


@pytest.mark.anyio
async def test_completed_redelivery_skips_actor_and_replays_successors() -> (
    None
):
    """Proves durable completion avoids duplicate GPU execution after a crash."""
    publisher = _Publisher()
    dispatcher = _Dispatcher()
    routes = PipelineRouteTable(_pipeline())
    ledger = MemoryExecutionLedger()
    handler = CommandHandler(
        routes=routes,
        publisher=publisher,
        dispatcher=dispatcher,
        ledger=ledger,
        topics=TopicLayout(),
        metrics=PipelineMetrics(),
        publication_gate=_PublicationGate(),
    )
    command = PipelineCommand(
        correlation_id=uuid4(),
        pipeline="vision",
        step="infer",
        step_type=StepType.INFERENCE,
        resource_class=ResourceClass.GPU,
    )

    await handler.handle(command)
    first_downstream = next(
        item
        for item in publisher.items
        if item.topic == TopicLayout().commands_cpu
    )
    lineage_events = (
        LineageEvent.model_validate(item.message)
        for item in publisher.items
        if item.topic == TopicLayout().lineage
    )
    completed_lineage = next(
        event
        for event in lineage_events
        if event.status is EventStatus.COMPLETED
    )
    result_event = StepResult.model_validate(
        next(
            item.message
            for item in publisher.items
            if item.topic == TopicLayout().results
        )
    )
    await handler.handle(command)
    replayed_downstream = [
        item
        for item in publisher.items
        if item.topic == TopicLayout().commands_cpu
    ][-1]

    assert dispatcher.calls == 1
    assert first_downstream.key == replayed_downstream.key
    downstream = PipelineCommand.model_validate(first_downstream.message)
    assert downstream.causation_id == result_event.event_id
    assert downstream.admission is None
    assert (
        downstream.lineage == f"lineage:{downstream.step}:{downstream.event_id}"
    )
    assert completed_lineage.output_refs == (str(result_event.event_id),)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("tenant_id", "another-tenant"),
        ("pipeline", "another-revision"),
        ("admission", "another-admission"),
    ],
)
async def test_cached_result_with_changed_scope_cannot_be_released(
    field: str, value: str
) -> None:
    command = PipelineCommand(
        correlation_id=uuid4(),
        tenant_id="tenant-1",
        pipeline="vision",
        step="infer",
        step_type=StepType.INFERENCE,
        resource_class=ResourceClass.GPU,
    )
    cached = await _Dispatcher().dispatch(command)
    ledger = MemoryExecutionLedger()
    await ledger.claim(command)
    await ledger.complete(command, cached.model_copy(update={field: value}))
    publisher = _Publisher()
    dispatcher = _Dispatcher()
    handler = CommandHandler(
        routes=PipelineRouteTable(_pipeline()),
        publisher=publisher,
        dispatcher=dispatcher,
        ledger=ledger,
        topics=TopicLayout(),
        metrics=PipelineMetrics(),
        publication_gate=_PublicationGate(),
    )

    with pytest.raises(GolDenied, match="cached result unavailable"):
        await handler.handle(command)

    assert publisher.items == []
    assert dispatcher.calls == 0


@pytest.mark.anyio
async def test_actor_failure_publishes_bounded_retry() -> None:
    """Increments attempts durably instead of creating an infinite poison loop."""
    publisher = _Publisher()
    handler = CommandHandler(
        routes=PipelineRouteTable(_pipeline(max_retries=1)),
        publisher=publisher,
        dispatcher=_Dispatcher(
            CommandProcessingError(
                "temporary GPU failure", code=ErrorCode.UNAVAILABLE
            )
        ),
        ledger=MemoryExecutionLedger(),
        topics=TopicLayout(),
        metrics=PipelineMetrics(),
        publication_gate=_PublicationGate(),
    )
    command = PipelineCommand(
        correlation_id=uuid4(),
        pipeline="vision",
        step="infer",
        step_type=StepType.INFERENCE,
        resource_class=ResourceClass.GPU,
    )

    result = await handler.handle(command)

    retry = next(
        item.message
        for item in publisher.items
        if item.topic == TopicLayout().commands_gpu
    )
    assert result is None
    assert isinstance(retry, dict)
    assert retry["attempt"] == 1
    assert not any(
        item.topic == TopicLayout().dead_letter for item in publisher.items
    )


@pytest.mark.anyio
async def test_failed_command_retains_a_safe_diagnostic_code() -> None:
    """Durable status and dead letters identify the phase without private details."""
    cause = CommandProcessingError(
        "private receipt details",
        code=ErrorCode.ACCESS_DENIED,
        phase=VisionPhase.RUNTIME_OPEN,
    )

    class Ledger(MemoryExecutionLedger):
        error: str | None = None

        async def fail(
            self, command: PipelineCommand, error: Exception
        ) -> None:
            self.error = str(error)
            await super().fail(command, error)

    ledger = Ledger()
    publisher = _Publisher()
    topics = TopicLayout()
    handler = CommandHandler(
        routes=PipelineRouteTable(_pipeline(max_retries=3)),
        publisher=publisher,
        dispatcher=_Dispatcher(cause),
        ledger=ledger,
        topics=topics,
        metrics=PipelineMetrics(),
        publication_gate=_PublicationGate(),
    )
    command = PipelineCommand(
        correlation_id=uuid4(),
        pipeline="vision",
        step="infer",
        step_type=StepType.INFERENCE,
        resource_class=ResourceClass.GPU,
    )
    assert await handler.handle(command) is None
    assert ledger.error is not None
    assert Failure.model_validate_json(ledger.error) == cause.failure
    dead_letter = next(
        item.message
        for item in publisher.items
        if item.topic == topics.dead_letter
    )
    assert StepResult.model_validate(dead_letter).failure == cause.failure
    assert "private receipt" not in str(dead_letter)


@pytest.fixture
def classification_routes() -> PipelineRouteTable:
    """Provides two immutable destinations for replaying a classifier result."""
    config = _pipeline()
    config.pipeline[:] = [
        PipelineStep.model_validate(
            {
                "step": "classify",
                "type": "route",
                "input_from": ["image_source"],
                "routing": "slm",
                "branches": {"legal": ["legal"], "other": ["other"]},
            }
        ),
        PipelineStep(step="legal", type=StepType.SINK, input_from=["classify"]),
        PipelineStep(step="other", type=StepType.SINK, input_from=["classify"]),
    ]
    return PipelineRouteTable(config)


@pytest.mark.anyio
async def test_routing_decision_survives_replay_without_reclassifying(
    classification_routes: PipelineRouteTable,
) -> None:

    class Classifier(_Dispatcher):
        async def dispatch(self, command: PipelineCommand) -> StepResult:
            result = await super().dispatch(command)
            return result.model_copy(
                update={
                    "output": {
                        "branch": "legal" if self.calls == 1 else "other",
                        "routing_model": "api-backup"
                        if self.calls == 1
                        else "local",
                        "routing_fallback": self.calls == 1,
                    }
                }
            )

    dispatcher = Classifier()
    publisher = _Publisher()
    topics = TopicLayout()
    handler = CommandHandler(
        routes=classification_routes,
        publisher=publisher,
        dispatcher=dispatcher,
        ledger=MemoryExecutionLedger(),
        topics=topics,
        metrics=PipelineMetrics(),
        publication_gate=_PublicationGate(),
    )
    command = PipelineCommand(
        correlation_id=uuid4(),
        pipeline="vision",
        step="classify",
        step_type=StepType.ROUTE,
        resource_class=ResourceClass.CPU,
    )
    await handler.handle(command)
    await handler.handle(command)
    assert dispatcher.calls == 1
    successors = [
        PipelineCommand.model_validate(item.message)
        for item in publisher.items
        if item.topic == topics.commands_for(ResourceClass.CPU)
    ]
    first, replayed = successors
    assert first.step == replayed.step == "legal"
    assert first.event_id == replayed.event_id
    assert all(
        command.payload["routing_model"] == "api-backup"
        and command.payload["routing_fallback"] is True
        for command in successors
    )


@pytest.mark.anyio
async def test_replay_with_an_unroutable_result_does_not_publish(
    classification_routes: PipelineRouteTable,
) -> None:
    """Rejects an invalid cached branch before sending any broker events."""
    command = PipelineCommand(
        correlation_id=uuid4(),
        pipeline="vision",
        step="classify",
        step_type=StepType.ROUTE,
        resource_class=ResourceClass.CPU,
    )
    cached = await _Dispatcher().dispatch(command)
    ledger = MemoryExecutionLedger()
    await ledger.claim(command)
    await ledger.complete(
        command, cached.model_copy(update={"output": {"branch": "unknown"}})
    )
    publisher = _Publisher()
    dispatcher = _Dispatcher()
    handler = CommandHandler(
        routes=classification_routes,
        publisher=publisher,
        dispatcher=dispatcher,
        ledger=ledger,
        topics=TopicLayout(),
        metrics=PipelineMetrics(),
        publication_gate=_PublicationGate(),
    )

    with pytest.raises(RouteCompilationError, match="declared branch label"):
        await handler.handle(command)

    assert publisher.items == []
    assert dispatcher.calls == 0


class _PublicationGate:
    def __init__(self) -> None:
        self.allowed = True
        self.calls = 0
        self.admissions: list[str | None] = []

    async def resume(self, command: PipelineCommand) -> str:
        assert command.lineage is not None
        return "opaque-server-handle"

    async def authorize_state(self, command: PipelineCommand) -> None:
        return None

    @asynccontextmanager
    async def protect(
        self,
        command: PipelineCommand,
        *,
        handoff: PipelineCommand | None = None,
    ) -> AsyncGenerator[str | None]:
        self.calls += 1
        self.admissions.append(command.admission)
        if not self.allowed:
            raise GolDenied("GOL publication unavailable")
        yield f"lineage:{handoff.step}:{handoff.event_id}" if handoff else None


@pytest.mark.anyio
@pytest.mark.parametrize("cached", [False, True])
@pytest.mark.parametrize("failure", [GolDenied, GolUnavailable])
async def test_live_state_decision_precedes_new_or_cached_ledger_lookup(
    cached: bool, failure: type[GolDenied] | type[GolUnavailable]
) -> None:
    """A refused state decision leaves the ledger, worker and broker untouched."""
    events: list[str] = []

    class Gate(_PublicationGate):
        async def resume(self, command: PipelineCommand) -> str:
            events.append("resume lineage")
            return await super().resume(command)

        async def authorize_state(self, command: PipelineCommand) -> None:
            assert command.admission == "opaque-server-handle"
            events.append("authorize ledger")
            raise failure("State authorization unavailable")

    class Ledger(MemoryExecutionLedger):
        async def claim(self, command: PipelineCommand) -> ExecutionClaim:
            events.append("claim command")
            return await super().claim(command)

    command = PipelineCommand(
        correlation_id=uuid4(),
        tenant_id="tenant-1",
        pipeline="vision",
        step="infer",
        step_type=StepType.INFERENCE,
        resource_class=ResourceClass.GPU,
        lineage="signed-lineage",
    )
    ledger = Ledger()
    if cached:
        previous = command.model_copy(
            update={"admission": "opaque-server-handle"}
        )
        await ledger.claim(previous)
        await ledger.complete(previous, await _Dispatcher().dispatch(previous))
        events.clear()

    publisher = _Publisher()
    dispatcher = _Dispatcher()
    handler = CommandHandler(
        routes=PipelineRouteTable(_pipeline()),
        publisher=publisher,
        dispatcher=dispatcher,
        ledger=ledger,
        topics=TopicLayout(),
        metrics=PipelineMetrics(),
        publication_gate=Gate(),
    )

    with pytest.raises(failure):
        await handler.handle(command)

    assert events == ["resume lineage", "authorize ledger"]
    assert dispatcher.calls == 0
    assert publisher.items == []


@pytest.mark.anyio
async def test_completed_lineage_preflight_failure_replays_durable_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A temporary admission failure leaves the completed actor result replayable."""

    class InterruptedGate(_PublicationGate):
        interrupted = False

        @asynccontextmanager
        async def protect(
            self,
            command: PipelineCommand,
            *,
            handoff: PipelineCommand | None = None,
        ) -> AsyncGenerator[str | None]:
            if self.calls == 2 and not self.interrupted:
                self.interrupted = True
                raise GolUnavailable("private transport detail")
            async with super().protect(command, handoff=handoff) as receipt:
                yield receipt

    publisher = _Publisher()
    dispatcher = _Dispatcher()
    warning = Mock()
    monkeypatch.setattr(
        "galadril_vision.streaming.handlers.logger", Mock(warning=warning)
    )
    topics = TopicLayout()
    handler = CommandHandler(
        routes=PipelineRouteTable(_pipeline()),
        publisher=publisher,
        dispatcher=dispatcher,
        ledger=MemoryExecutionLedger(),
        topics=topics,
        metrics=PipelineMetrics(),
        publication_gate=InterruptedGate(),
    )
    command = PipelineCommand(
        correlation_id=uuid4(),
        pipeline="vision",
        step="infer",
        step_type=StepType.INFERENCE,
        resource_class=ResourceClass.GPU,
        admission="opaque-server-handle",
    )
    with pytest.raises(GolUnavailable):
        await handler.handle(command)
    assert [item.topic for item in publisher.items] == [
        topics.lineage,
        topics.results,
    ]
    warning.assert_called_once_with(
        "pipeline_publication_failed",
        phase="authorize",
        topic=topics.lineage,
        status="completed",
        error_type="GolUnavailable",
    )

    await handler.handle(command)
    assert dispatcher.calls == 1
    result_keys = [
        item.key for item in publisher.items if item.topic == topics.results
    ]
    assert len(result_keys) == 2 and result_keys[0] == result_keys[1]
    lineage = [
        item.message for item in publisher.items if item.topic == topics.lineage
    ]
    assert [item["status"] for item in lineage if isinstance(item, dict)] == [
        "running",
        "completed",
    ]


@pytest.mark.anyio
async def test_denied_running_lineage_can_reacquire_the_same_command() -> None:
    """A refused first publication must not leave an actor lease in progress."""

    class Ledger(MemoryExecutionLedger):
        deferred: str | None = None

        async def defer(
            self, command: PipelineCommand, error: Exception
        ) -> None:
            self.deferred = str(error)
            await super().defer(command, error)

        async def fail(
            self, command: PipelineCommand, error: Exception
        ) -> None:
            pytest.fail("A command awaiting broker redelivery is not terminal")

    publisher = _Publisher()
    gate = _PublicationGate()
    gate.allowed = False
    dispatcher = _Dispatcher()
    ledger = Ledger()
    handler = CommandHandler(
        routes=PipelineRouteTable(_pipeline()),
        publisher=publisher,
        dispatcher=dispatcher,
        ledger=ledger,
        topics=TopicLayout(),
        metrics=PipelineMetrics(),
        publication_gate=gate,
    )
    command = PipelineCommand(
        correlation_id=uuid4(),
        pipeline="vision",
        step="infer",
        step_type=StepType.INFERENCE,
        resource_class=ResourceClass.GPU,
    )

    with pytest.raises(GolDenied):
        await handler.handle(command)
    assert publisher.items == []
    assert dispatcher.calls == 0
    assert ledger.deferred is not None
    deferred = Failure.model_validate_json(ledger.deferred)
    assert deferred.code is ErrorCode.ACCESS_DENIED
    assert deferred.phase is VisionPhase.RUNNING_LINEAGE

    gate.allowed = True
    assert await handler.handle(command) is not None
    await handler.handle(command)
    assert dispatcher.calls == 1


@pytest.mark.anyio
async def test_causal_lineage_is_exchanged_before_dispatch() -> None:
    class Gate(_PublicationGate):
        async def resume(self, command: PipelineCommand) -> str:
            assert command.lineage == "signed-lineage"
            return "fresh-admission"

        async def authorize_state(self, command: PipelineCommand) -> None:
            assert command.admission == "fresh-admission"

    config = _pipeline()
    config.pipeline.append(
        PipelineStep.model_validate(
            {
                "step": "causal",
                "type": "causal",
                "input_from": [],
                "params": {"trigger": "on_demand"},
            }
        )
    )
    handler = CommandHandler(
        routes=PipelineRouteTable(config),
        publisher=_Publisher(),
        dispatcher=_Dispatcher(),
        ledger=MemoryExecutionLedger(),
        topics=TopicLayout(),
        metrics=PipelineMetrics(),
        publication_gate=Gate(),
    )
    command = PipelineCommand.model_validate(
        {
            "correlation_id": uuid4(),
            "pipeline": "vision",
            "step": "causal",
            "step_type": "causal",
            "resource_class": "causal",
            "lineage": "signed-lineage",
        }
    )
    result = await handler.handle(command)
    assert result is not None
    assert result.admission == "fresh-admission"


@pytest.mark.anyio
async def test_ingress_without_authority_publishes_no_payload() -> None:
    publisher = _Publisher()
    handler = IngressHandler(
        pipeline="vision",
        routes=PipelineRouteTable(_pipeline()),
        publisher=publisher,
        topics=TopicLayout(),
        metrics=PipelineMetrics(),
    )
    with pytest.raises(GolDenied):
        await handler.handle(_envelope())
    assert publisher.items == []


@pytest.mark.anyio
async def test_malformed_ingress_cannot_disclose_its_raw_error_or_payload() -> (
    None
):
    publisher = _Publisher()
    handler = IngressHandler(
        pipeline="vision",
        routes=PipelineRouteTable(_pipeline()),
        publisher=publisher,
        topics=TopicLayout(),
        metrics=PipelineMetrics(),
    )
    envelope = _envelope().model_copy(
        update={"payload": {"secret_field_name": "secret_value"}}
    )
    assert await handler.handle(envelope) == ()
    assert publisher.items == []


@pytest.mark.anyio
async def test_completed_replay_rechecks_transfer_without_reexecuting_effects() -> (
    None
):
    publisher = _Publisher()
    gate = _PublicationGate()
    dispatcher = _Dispatcher()
    handler = CommandHandler(
        routes=PipelineRouteTable(_pipeline()),
        publisher=publisher,
        dispatcher=dispatcher,
        ledger=MemoryExecutionLedger(),
        topics=TopicLayout(),
        metrics=PipelineMetrics(),
        publication_gate=gate,
    )
    command = PipelineCommand(
        correlation_id=uuid4(),
        pipeline="vision",
        step="infer",
        step_type=StepType.INFERENCE,
        resource_class=ResourceClass.GPU,
        admission="opaque-server-handle",
    )
    await handler.handle(command)
    first_count = len(publisher.items)
    gate.allowed = False
    with pytest.raises(GolDenied):
        await handler.handle(command)
    assert len(publisher.items) == first_count
    assert dispatcher.calls == 1
    assert gate.calls > first_count
    gate.allowed = True
    await handler.handle(command)
    # Replaying a completed claim emits successors without another RUNNING.
    assert [item.topic for item in publisher.items[first_count:]] == [
        item.topic for item in publisher.items[1:first_count]
    ]
    assert dispatcher.calls == 1


@pytest.mark.anyio
async def test_concrete_gate_preserves_scope_and_fresh_release_checks() -> None:
    class Gateway:
        def __init__(self) -> None:
            self.opens: list[tuple[GolRequest, str]] = []
            self.transfers = 0
            self.allowed = True

        async def open(self, request: GolRequest, admission: str) -> GolLease:
            self.opens.append((request, admission))
            return GolLease.model_validate(
                {
                    "tenantId": "tenant-1",
                    "ontologyId": "communication.mail",
                    "ontologyVersion": "1.0.0",
                    "sourceRevision": "source-one",
                    "generationId": "generation-one",
                    "contextId": "same-context",
                    "symbols": [
                        {
                            "key": "communication.mail::Message",
                            "name": "Message",
                            "kind": "entity",
                            "version": "1.0.0",
                        }
                    ],
                }
            )

        async def resume(self, *_args: object, **_kwargs: object) -> Never:
            raise AssertionError("Unexpected lineage resumption")

        def authorized_reads(self, *_args: object, **_kwargs: object) -> Never:
            raise AssertionError("Unexpected state read")

        @asynccontextmanager
        async def protected(
            self,
            request: GolRequest,
            selected: GolLease,
            admission: str,
            *,
            effects: object,
        ) -> AsyncGenerator[tuple[None]]:
            self.transfers += 1
            if not self.allowed:
                raise GolDenied("GOL publication unavailable")
            yield (None,)

    gateway = Gateway()
    config = VisionConfig.model_construct(
        name="tenant-1/mail/revision-one",
        runtime_tenant_id="tenant-1",
        runtime_pipeline_id="mail",
        runtime_revision_id="revision-one",
        pipeline=[
            PipelineStepConfig(
                step="__linked_1",
                type="sink",
                input_from=["infer"],
                origin=PipelineOrigin(
                    pipeline_id="origin-mail",
                    revision_id="origin-revision-1234567890",
                    block_id="origin-sink",
                ),
                params={
                    "gol_transfer_symbol_key": "communication.mail::Message"
                },
            )
        ],
    )
    gate = GatewayPublicationGate(config, GolRuntimeManager(gateway))
    command = PipelineCommand(
        correlation_id=uuid4(),
        tenant_id="tenant-1",
        pipeline=config.name,
        step="__linked_1",
        step_type=StepType.SINK,
        resource_class=ResourceClass.CPU,
        admission="opaque-server-handle",
        payload={"record": {"storage_path": "s3://raw/tenant-1/source/object"}},
    )
    await gate.authorize_state(command)
    async with gate.protect(command):
        pass
    gateway.allowed = False
    with pytest.raises(GolDenied):
        async with gate.protect(command):
            pass
    assert gateway.transfers == 2
    assert len(gateway.opens) == 3
    assert all(
        request.pipeline_id == "mail"
        and request.pipeline_revision_id == "revision-one"
        and request.block_id == "__linked_1"
        and request.source_object_id == "raw:tenant-1/source/object"
        and request.metadata_target == "communication.mail::Message"
        and admission == "opaque-server-handle"
        for request, admission in gateway.opens
    )
    for untrusted in (
        command.model_copy(update={"tenant_id": "tenant-2"}),
        command.model_copy(update={"admission": None}),
        command.model_copy(
            update={
                "payload": {
                    "record": {"storage_path": "s3://raw/tenant-2/secret"}
                }
            }
        ),
    ):
        with pytest.raises(GolDenied):
            async with gate.protect(untrusted):
                pass
    assert len(gateway.opens) == 3


@pytest.mark.anyio
async def test_kafka_io_remains_inside_the_live_permit() -> None:
    class Gate(_PublicationGate):
        held = False

        @asynccontextmanager
        async def protect(
            self,
            command: PipelineCommand,
            *,
            handoff: PipelineCommand | None = None,
        ) -> AsyncGenerator[str | None]:
            self.held = True
            try:
                async with super().protect(command, handoff=handoff) as receipt:
                    yield receipt
            finally:
                self.held = False

    gate = Gate()

    class Publisher(_Publisher):
        async def publish(
            self,
            message: object,
            topic: str,
            *,
            key: bytes | str | None = None,
            headers: dict[str, str] | None = None,
            correlation_id: str | None = None,
            no_confirm: bool = False,
        ) -> object:
            assert gate.held, (
                "Kafka I/O escaped the host-retained effect boundary"
            )
            return await super().publish(
                message,
                topic,
                key=key,
                headers=headers,
                correlation_id=correlation_id,
                no_confirm=no_confirm,
            )

    publisher = Publisher()
    handler = IngressHandler(
        pipeline="vision",
        routes=PipelineRouteTable(_pipeline()),
        publisher=publisher,
        topics=TopicLayout(),
        metrics=PipelineMetrics(),
        publication_gate=gate,
    )
    assert await handler.handle(_envelope())
    assert len(publisher.items) == 2
    assert not gate.held


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
