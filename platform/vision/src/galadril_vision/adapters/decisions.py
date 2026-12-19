"""Adapt an authenticated partition replay to the decision lifecycle."""

from collections.abc import Mapping
from typing import Protocol, runtime_checkable
from uuid import UUID

from amarth.decision_contract import DecisionMethod
from amarth.decision_memory import advance
from amarth.scenario_contract import Result
from galadril_inference.partition.contracts import Snapshot
from galadril_inference.partition.execution import PartitionModel, digest
from opentelemetry import trace
from pydantic import JsonValue, TypeAdapter


@runtime_checkable
class DecisionProvider(Protocol):
    """Only trusted, loaded scientific implementations contribute methods."""

    def decision_methods(self) -> tuple[DecisionMethod, ...]:
        """Return the versioned contracts installed on this worker."""
        ...


def append_decision(
    model: PartitionModel,
    rows: Snapshot,
    previous: Mapping[str, JsonValue],
    action: dict[str, JsonValue],
    request_id: UUID,
    observed_ms: int,
) -> dict[str, JsonValue]:
    """Reuse the original simulation. Never score new observations as model inputs."""
    parent = previous.get("run_id")
    timestamp = previous.get("observed_ms")
    if (
        not isinstance(parent, str)
        or type(timestamp) is not int
        or timestamp >= observed_ms
        or previous.get("data_digest") != digest(rows.root)
        or str(request_id) == previous.get("request_id")
    ):
        raise ValueError("Invalid decision predecessor")
    result = Result.model_validate(previous.get("scenario"))
    with trace.get_tracer(__name__).start_as_current_span(
        "vision.inference.decision",
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        memory = advance(
            result,
            previous.get("decision"),
            action,
            parent=parent,
            request_id=str(request_id),
            at_ms=observed_ms,
            extensions=model.decision_methods()
            if isinstance(model, DecisionProvider)
            else (),
        )
        span.set_attribute("decision.phase", memory.phase)
        span.set_attribute("decision.samples", len(memory.samples))
        if memory.evaluation:
            span.set_attribute("decision.status", memory.evaluation.status)
        return {
            **{
                k: v
                for k, v in previous.items()
                if k not in {"run_id", "branch_runs", "event_id"}
            },
            "observed_ms": observed_ms,
            "request_id": str(request_id),
            "base_run": previous.get("base_run") or parent,
            "parent_run": parent,
            "decision": TypeAdapter(dict[str, JsonValue]).validate_python(
                memory.model_dump(mode="json")
            ),
        }
