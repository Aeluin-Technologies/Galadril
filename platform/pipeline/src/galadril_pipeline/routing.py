"""Allocation-conscious route compilation for the event-driven pipeline."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from pydantic import JsonValue, TypeAdapter

from galadril_pipeline.config import PipelineConfig, StepType, TriggerType
from galadril_pipeline.events import ResourceClass


class RouteCompilationError(ValueError):
    """Raised when a configured graph has ambiguous streaming semantics."""


@dataclass(frozen=True, slots=True)
class StepRoute:
    """Precomputed immutable routing information for one execution step."""

    step: str
    step_type: StepType
    resource_class: ResourceClass
    dependencies: tuple[str, ...]
    downstream: tuple[str, ...]
    scheduled: bool
    max_retries: int


_OBJECT = TypeAdapter(dict[str, JsonValue])


def _investigate(output: Mapping[str, JsonValue]) -> bool:
    """Match the native dispatcher's persisted discovery decision."""
    try:
        data = _OBJECT.validate_python(output.get("data"), strict=True)
        prediction = _OBJECT.validate_python(
            data.get("prediction"), strict=True
        )
        result = _OBJECT.validate_python(
            prediction.get("partition"), strict=True
        )
        record = _OBJECT.validate_python(output.get("record"), strict=True)
        event = _OBJECT.validate_python(record.get("gol_value"), strict=True)
        text = event.get("partition_report")
        if not isinstance(text, str) or len(text.encode()) > 131072:
            raise ValueError
        stored = _OBJECT.validate_json(text, strict=True)
        if result.get("investigate") is not True or json.dumps(
            result, sort_keys=True, allow_nan=False
        ) != json.dumps(stored, sort_keys=True, allow_nan=False):
            raise ValueError
        discovery = _OBJECT.validate_python(
            result.get("discovery"), strict=True
        )
        findings = discovery.get("findings")
        if not isinstance(findings, list) or len(findings) > 512:
            raise ValueError
        active = False
        for item in findings:
            if not isinstance(item, dict) or not isinstance(
                flag := item.get("active"), bool
            ):
                raise ValueError
            active |= flag
        return active and "parent_run" not in result
    except (ValueError, RecursionError):
        raise RouteCompilationError("Invalid investigation decision") from None


class PipelineRouteTable:
    """Provides constant-time source and step routing without per-event graph walks."""

    __slots__ = (
        "_routes",
        "_scheduled",
        "_source_entries",
        "_branches",
        "_filters",
        "_investigations",
    )

    def __init__(self, config: PipelineConfig) -> None:
        """Compiles and validates streaming routes from a pipeline definition."""
        # Lists are used only during startup compilation; runtime routes are tuples.
        mutable_downstream: dict[str, list[str]] = {
            source.id: [] for source in config.sources
        }
        for step in config.pipeline:
            mutable_downstream[step.step] = []

        dependencies: dict[str, tuple[str, ...]] = {}
        for step in config.pipeline:
            if step.type is StepType.PIPELINE:
                raise RouteCompilationError(
                    "Pipeline transfers must be expanded by Registry before execution"
                )
            is_detached = step.params.trigger in {
                TriggerType.CRON,
                TriggerType.ON_DEMAND,
            }
            union = (
                step.type is StepType.FORWARD
                and (step.params.model_extra or {}).get("merge") == "union"
            )
            if not is_detached and (
                not step.input_from or (len(step.input_from) != 1 and not union)
            ):
                raise RouteCompilationError(
                    f"Streaming step '{step.step}' must have exactly one input; "
                    "declare an explicit stateful join before using multiple inputs"
                )
            # Published unions may contain repeated edges from older editors.
            inputs = (
                tuple(dict.fromkeys(step.input_from))
                if union
                else tuple(step.input_from)
            )
            dependencies[step.step] = inputs
            if is_detached:
                continue
            for source in inputs:
                mutable_downstream[source].append(step.step)

        routes: dict[str, StepRoute] = {}
        for step in config.pipeline:
            routes[step.step] = StepRoute(
                step=step.step,
                step_type=step.type,
                resource_class=_resource_class(step.type),
                dependencies=dependencies[step.step],
                downstream=tuple(mutable_downstream[step.step]),
                scheduled=step.params.trigger
                in {
                    TriggerType.CRON,
                    TriggerType.ON_DEMAND,
                },
                max_retries=step.params.retry_policy.max_retries,
            )

        source_entries = {
            source.id: tuple(mutable_downstream[source.id])
            for source in config.sources
        }
        scheduled = tuple(
            step.step
            for step in config.pipeline
            if step.params.trigger is TriggerType.CRON
        )
        branches: dict[str, Mapping[str, tuple[str, ...]]] = {}
        for step in config.pipeline:
            if step.type is not StepType.ROUTE:
                continue
            destinations: set[str] = set()
            for targets in step.branches.values():
                if not targets or len(set(targets)) != len(targets):
                    raise RouteCompilationError(
                        "Branch destinations must be non-empty and unique"
                    )
                destinations.update(targets)
            if destinations != set(mutable_downstream[step.step]):
                raise RouteCompilationError(
                    "Branches must cover exactly the immediate streaming consumers"
                )
            branches[step.step] = MappingProxyType(
                {
                    label: tuple(targets)
                    for label, targets in step.branches.items()
                }
            )
        self._investigations: Mapping[str, tuple[str, ...]] = MappingProxyType(
            {
                step.step: tuple(
                    child
                    for child in mutable_downstream[step.step]
                    if routes[child].step_type is StepType.SINK
                )
                for step in config.pipeline
                if step.type is StepType.INFERENCE
                and (step.params.model_extra or {}).get("investigate") is True
            }
        )
        self._filters = frozenset(
            step.step
            for step in config.pipeline
            if step.type is StepType.FILTER
        )
        self._branches = MappingProxyType(branches)
        self._routes: Mapping[str, StepRoute] = MappingProxyType(routes)
        self._source_entries: Mapping[str, tuple[str, ...]] = MappingProxyType(
            source_entries
        )
        self._scheduled = scheduled

    @property
    def scheduled_steps(self) -> tuple[str, ...]:
        """Returns steps started by the deterministic timer publisher."""
        return self._scheduled

    def route(self, step: str) -> StepRoute:
        """Returns an immutable route or raises a clear configuration error."""
        try:
            return self._routes[step]
        except KeyError as error:
            raise RouteCompilationError(
                f"Unknown pipeline step: '{step}'"
            ) from error

    def entry_steps(self, source: str) -> tuple[str, ...]:
        """Returns immediate event-driven consumers for a source."""
        try:
            return self._source_entries[source]
        except KeyError as error:
            raise RouteCompilationError(
                f"Unknown pipeline source: '{source}'"
            ) from error

    def successors(
        self, step: str, output: Mapping[str, JsonValue]
    ) -> tuple[str, ...]:
        """Uses the persisted label so replay cannot repeat a model decision."""
        if step in self._investigations and not _investigate(output):
            return self._investigations[step]
        if step in self._filters:
            decision = output.get("filter_accepted")
            if not isinstance(decision, bool):
                raise RouteCompilationError(
                    "Filter requires an explicit boolean decision"
                )
            return self.route(step).downstream if decision else ()
        branches = self._branches.get(step)
        if branches is None:
            return self.route(step).downstream
        label = output.get("branch")
        if not isinstance(label, str) or label not in branches:
            raise RouteCompilationError(
                "Routing result requires a declared branch label"
            )
        return branches[label]


def _resource_class(step_type: StepType) -> ResourceClass:
    """Maps semantic steps to independently scalable execution pools."""
    if step_type is StepType.INFERENCE:
        return ResourceClass.GPU
    if step_type is StepType.CAUSAL:
        return ResourceClass.CAUSAL
    return ResourceClass.CPU
