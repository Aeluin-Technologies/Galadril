"""Correlate the three independently delivered results of a retail pipeline."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from uuid import UUID, uuid5

from galadril_pipeline.config import StepType
from galadril_pipeline.events import EventStatus, StepResult
from galadril_pipeline.telemetry_contract import VisionResourceClass

_STEP_CONTRACTS = {
    "infer": (StepType.INFERENCE, VisionResourceClass.GPU),
    "resolve": (StepType.RESOLVE, VisionResourceClass.CPU),
    "sink": (StepType.SINK, VisionResourceClass.CPU),
}


@dataclass(frozen=True, slots=True)
class PipelineObservation:
    """The three exact pipeline events and the final Kafka receipt time."""

    inference: StepResult
    resolution: StepResult
    sink: StepResult
    observed_at: float


@dataclass(slots=True)
class _PendingPipeline:
    completion: asyncio.Future[PipelineObservation]
    stages: dict[str, StepResult] = field(default_factory=dict)
    correlation: UUID | None = None


def _check_successor(
    predecessor: StepResult | None, successor: StepResult | None
) -> None:
    if (
        predecessor is not None
        and successor is not None
        and successor.command_id
        != uuid5(predecessor.command_id, f"step:{successor.step}")
    ):
        raise ValueError("Unexpected pipeline command in command load")


class CorrelatedPipelineResults:
    """Owns bounded matching in the benchmark event loop for one publication."""

    def __init__(self, tenant: str, publication: str, *, capacity: int) -> None:
        if capacity <= 0:
            raise ValueError("Command load requires a positive in-flight bound")
        self._tenant = tenant
        self._publication = publication
        self._capacity = capacity
        self._pending: dict[str, _PendingPipeline] = {}
        self._sources: set[str] = set()
        self._correlations: set[UUID] = set()
        self._commands: set[UUID] = set()
        self._events: set[UUID] = set()
        self.completed = 0
        self.peak_pending = 0

    def reserve(self, source_key: str) -> asyncio.Future[PipelineObservation]:
        """Register an exact Gateway-promoted source before broker publication."""
        storage_path = f"s3://lake/{source_key}"
        if storage_path in self._sources:
            raise ValueError("Duplicate workload source")
        if len(self._pending) >= self._capacity:
            raise ValueError("Command load exceeded its in-flight bound")

        completion = asyncio.get_running_loop().create_future()
        self._pending[storage_path] = _PendingPipeline(completion)
        self._sources.add(storage_path)
        self.peak_pending = max(self.peak_pending, len(self._pending))
        return completion

    def deliver(self, result: StepResult, observed_at: float) -> None:
        """Accept each successful stage once and prove its command chain."""
        if (
            result.tenant_id != self._tenant
            or result.pipeline != self._publication
            or result.status is not EventStatus.COMPLETED
            or _STEP_CONTRACTS.get(result.step)
            != (result.step_type, result.resource_class)
            or result.causation_id != result.command_id
        ):
            raise ValueError("Command load observed a foreign or failed stage")
        if (
            result.command_id in self._commands
            or result.event_id in self._events
        ):
            raise ValueError("Duplicate pipeline stage in command load")

        record = result.output.get("record")
        path = record.get("storage_path") if isinstance(record, dict) else None
        pending = self._pending.get(path) if isinstance(path, str) else None
        if pending is None or not isinstance(path, str):
            raise ValueError("Unexpected pipeline source in command load")
        if result.step in pending.stages:
            raise ValueError("Duplicate pipeline stage in command load")
        if (
            pending.correlation is None
            and result.correlation_id in self._correlations
        ) or (
            pending.correlation is not None
            and pending.correlation != result.correlation_id
        ):
            raise ValueError("Unexpected pipeline correlation in command load")

        stages = {**pending.stages, result.step: result}
        inference = stages.get("infer")
        resolution = stages.get("resolve")
        sink = stages.get("sink")
        _check_successor(inference, resolution)
        _check_successor(resolution, sink)

        pending.correlation = result.correlation_id
        self._correlations.add(result.correlation_id)
        self._commands.add(result.command_id)
        self._events.add(result.event_id)
        pending.stages = stages
        if (
            inference is not None
            and resolution is not None
            and sink is not None
        ):
            del self._pending[path]
            self.completed += 1
            pending.completion.set_result(
                PipelineObservation(inference, resolution, sink, observed_at)
            )
