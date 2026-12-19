"""Adapt an admitted raw observation array to a GOL-bound scientific job."""

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from functools import partial
from threading import Event
from typing import TYPE_CHECKING, Annotated, Literal
from uuid import UUID

import orjson
from galadril_inference.common.types import PredictionRequest
from galadril_inference.core.engine import InferenceEngine
from galadril_inference.partition.contracts import Plan, Report, Snapshot
from galadril_inference.partition.execution import (
    Job,
    Memo,
    PartitionModel,
    digest,
)
from galadril_ontology import (
    GolLease,
    active_gol_lease,
    active_gol_source_object_id,
    read_partition_scope,
    source_object_id,
)
from galadril_pipeline.config import (
    PipelineStep,
    StepParams,
    StepType,
    TriggerType,
)
from galadril_pipeline.events import PipelineCommand
from jsonschema.exceptions import ValidationError
from opentelemetry import trace
from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter

from galadril_vision.adapters.inference import (
    predict_with_admission,
    run_admitted,
)
from galadril_vision.adapters.partition_projection import project_snapshot
from galadril_vision.application.errors import CommandProcessingError
from galadril_vision.common.config import VisionConfig
from galadril_vision.identity.licorne import H3Projection

if TYPE_CHECKING:
    from amarth.scenario_contract import Result


_OBJECT = TypeAdapter(dict[str, JsonValue])


class _Scope(BaseModel):
    """Only the live Gateway response may supply prior results and overrides."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    rows: Annotated[
        list[dict[str, JsonValue]], Field(min_length=1, max_length=16384)
    ]
    prior: dict[str, JsonValue] | None
    branches: Annotated[list[dict[str, JsonValue]], Field(max_length=3)] = (
        Field(default_factory=list)
    )
    overrides: Annotated[
        dict[str, Literal["keep", "merge", "split"]], Field(max_length=128)
    ]
    request_id: UUID | None
    scenario: dict[str, JsonValue] | None = None
    decision: dict[str, JsonValue] | None = None

    def validate_mode(self, isolated: bool) -> None:
        """Keep scenario replay isolated and prevent truncating decision history."""
        if (self.scenario is not None and not isolated) or (
            isolated and (self.branches or self.overrides)
        ):
            raise ValueError("Invalid scenario request")
        if self.decision is None and self.prior and "decision" in self.prior:
            raise ValueError("Cannot drop decision lineage")

    async def apply_decision(
        self,
        model: str,
        scenario_model: PartitionModel | None,
        rows: Snapshot,
        occurred_at: datetime,
    ) -> dict[str, JsonValue]:
        """Append to one admitted optimization under the model's execution budget."""
        if (
            scenario_model is None
            or self.scenario is not None
            or not self.request_id
            or not self.prior
            or self.decision is None
        ):
            raise ValueError("Decision requires one pinned optimization")
        from galadril_vision.adapters.decisions import append_decision

        return await run_admitted(
            model,
            partial(
                append_decision,
                scenario_model,
                rows,
                self.prior,
                self.decision,
                self.request_id,
                (occurred_at - datetime(1970, 1, 1, tzinfo=UTC))
                // timedelta(milliseconds=1),
            ),
        )

    def replay(
        self, lease: GolLease, config: VisionConfig, step: PipelineStep
    ) -> tuple[Report, ...] | None:
        if self.prior is None:
            if self.branches:
                raise ValueError("Missing replay origin")
            return None
        return tuple(
            self._admit(report, lease, config, step)
            for report in (self.prior, *self.branches)
        )

    @staticmethod
    def _admit(
        report: dict[str, JsonValue],
        lease: GolLease,
        config: VisionConfig,
        step: PipelineStep,
    ) -> Report:
        for key, expected in (
            ("revision", config.runtime_revision_id),
            ("pipeline", config.runtime_pipeline_id),
            ("step", step.step),
            ("generation", lease.generation_id),
            ("source_revision", lease.source_revision),
            ("ontology", lease.ontology_id),
            ("model", step.model),
        ):
            if not expected or report.get(key) != expected:
                raise ValueError("Invalid replay scope")
        return Report.model_validate(
            {key: report[key] for key in Report.model_fields if key in report}
        )


def _is_manifest(data: object) -> bool:
    if isinstance(data, str):
        return data.lstrip().startswith("{")
    return isinstance(data, bytes) and data.lstrip().startswith(b"{")


def _prepare_input(
    data: object,
    manifest: dict[str, JsonValue] | None,
    plan: Plan,
    lease: GolLease,
    selector: str,
    config: VisionConfig,
    step: PipelineStep,
) -> tuple[Plan, Snapshot, _Scope | None, tuple[Report, ...] | None]:
    """Decode bounded inputs and authenticate prior coordinates off the event loop."""
    control = None
    prior = None
    if manifest is not None:
        control = _Scope.model_validate(manifest)
        prior = control.replay(lease, config, step)
        if control.overrides:
            plan = Plan.model_validate(
                {**plan.model_dump(), "overrides": control.overrides}
            )
        data = orjson.dumps(control.rows)
    return plan, project_snapshot(data, plan, lease, selector), control, prior


def requires_host_snapshot(step: PipelineStep, config: VisionConfig) -> bool:
    """Resolve scans and their direct partition investigations at the trusted host."""
    options: Mapping[str, object] = step.params.model_extra or {}
    if "partition" not in options:
        return False
    plan = Plan.model_validate(options["partition"])
    if plan.discovery is not None:
        return True
    return any(
        step.input_from == [parent.step]
        and parent.params.get("investigate") is True
        for parent in config.pipeline
    )


def _admit_input(
    command: PipelineCommand,
    step: PipelineStep,
    config: VisionConfig,
    record: Mapping[str, JsonValue],
    params: Mapping[str, object],
) -> tuple[GolLease, str, str, str]:
    """Bind the input, publication and exact model to the active GOL calculation."""
    lease = active_gol_lease()
    source = active_gol_source_object_id()
    selector = params.get("gol_symbol_key")
    transfer = params.get("gol_transfer_symbol_key")
    if (
        lease is None
        or not source
        or lease.tenant_id != command.tenant_id
        or command.tenant_id != config.runtime_tenant_id
        or not config.runtime_pipeline_id
        or not config.runtime_revision_id
        or command.pipeline != config.name
        or step.step != command.step
        or step.type != StepType.INFERENCE
        or command.step_type != step.type
        or not step.ontology_required
        or not step.model
        or not isinstance(selector, str)
        or not isinstance(transfer, str)
        or not lease.symbol(transfer)
        or not command.admission
        or source_object_id(record.get("storage_path"), command.tenant_id)
        != source
    ):
        raise CommandProcessingError("Partition admission unavailable")
    return lease, source, selector, step.model


def _isolated(config: VisionConfig, step: PipelineStep) -> None:
    """Only allow the sealed projection and its terminal signed-event producer."""
    if len(config.sources) != 1 or len(config.pipeline) != 2:
        raise ValueError("Invalid scenario graph")
    source = config.sources[0]
    producer, sink = sorted(
        config.pipeline, key=lambda item: item.step != step.step
    )
    if (
        source.parser != "text"
        or source.capability_id
        or step.capability_id
        or step.capability_binding
        or producer.step != step.step
        or producer.type != "inference"
        or producer.model != step.model
        or producer.input_from != [source.id]
        or sink.type != "sink"
        or sink.input_from != [step.step]
        or sink.model
    ):
        raise ValueError("Invalid scenario route")
    # PipelineConfig expands omitted scheduling fields when loading a publication.
    defaults = _OBJECT.validate_python(
        StepParams().model_dump(mode="json"), strict=True
    )
    for item in config.pipeline:
        if (
            not item.ontology_required
            or item.capability_id
            or item.artifact_path
            or item.branches
            or item.routing
            or item.origin
            or any(
                item.params.get(key, value) != value
                for key, value in defaults.items()
            )
        ):
            raise ValueError("Operational scenario route")
    fields = {
        "gol_transfer_symbol_key",
        "gol_event_symbol_key",
        "gol_symbol_key",
    }
    transfer = producer.params.get("gol_transfer_symbol_key")
    if (
        not transfer
        or any(sink.params.get(k) != transfer for k in fields)
        or sink.params.keys() - defaults.keys() - fields - {"ontology_id"}
        or producer.params.keys()
        - defaults.keys()
        - {
            "partition",
            "scenario",
            "gol_symbol_key",
            "gol_transfer_symbol_key",
            "ontology_id",
        }
    ):
        raise ValueError("Invalid scenario publication")


def _simulate(
    published: object,
    replacement: object,
    prior: object,
    model: PartitionModel,
    job: Job,
    report: Report,
    identity: tuple[str | None, ...],
    cancel: Event,
) -> "Result":
    """Load scientific dependencies off the event loop only for admitted scenarios."""
    from galadril_vision.adapters.scenarios import run_scenario

    return run_scenario(
        published, replacement, prior, model, job, report, identity, cancel
    )


async def _predict_partition(
    engine: InferenceEngine, model: str, job: Job, tenant_id: str
) -> Report:
    """Bind the prediction to the exact model and discovery plan before publication."""
    plan = job.plan
    with trace.get_tracer(__name__).start_as_current_span(
        "vision.inference.partition",
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        prediction = await predict_with_admission(
            engine,
            PredictionRequest(
                model_name=model,
                features={"partition_job": job},
                authenticated_tenant=tenant_id,
            ),
        )
        report = Report.model_validate(prediction.prediction.get("partition"))
        if report.model != model or report.version != plan.version:
            raise ValueError("Model identity mismatch")
        span.set_attribute("partition.count", len(report.nodes))
        span.set_attribute("partition.reused", job.memo.hits if job.memo else 0)
        discovery = report.discovery
        if (plan.discovery is None) != (discovery is None):
            raise ValueError("Unexpected discovery report")
        if discovery is not None:
            if (
                plan.discovery is None
                or discovery.series != plan.discovery.series
                or discovery.axes != plan.axes
                or discovery.alpha != plan.discovery.alpha
            ):
                raise ValueError("Unbound discovery report")
            span.set_attribute("discovery.family_size", discovery.family_size)
            span.set_attribute("discovery.truncated", discovery.truncated)
            span.set_attribute("discovery.comparisons", len(discovery.findings))
    return report


async def _scenario_result(
    model: str,
    published: object,
    control: _Scope | None,
    scenario_model: PartitionModel,
    job: Job,
    report: Report,
    identity: tuple[str | None, ...],
) -> dict[str, JsonValue]:
    """Run an isolated scenario with cancellation and an authorized reference."""
    stop = Event()
    previous = (
        control.prior["scenario"]
        if control and control.prior and "scenario" in control.prior
        else None
    )
    if control and control.prior is not None and not previous:
        raise ValueError("Missing authorized reference")
    with trace.get_tracer(__name__).start_as_current_span(
        "vision.inference.scenario",
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        result = await run_admitted(
            model,
            partial(
                _simulate,
                published,
                control.scenario if control else None,
                previous,
                scenario_model,
                job,
                report,
                identity,
                stop,
            ),
            cancel=stop,
        )
        span.set_attribute("scenario.replicas", result.plan.replications)
        span.set_attribute("scenario.reused", len(result.reused))
        span.set_attribute("scenario.variants", len(result.plan.variants))
        record_data = result.model_dump(mode="json", exclude_none=True)
        if search := result.optimization:
            span.set_attribute("optimization.evaluated", search.evaluated)
            span.set_attribute("optimization.reused", search.reused)
            span.set_attribute("optimization.work", search.work)
            span.set_attribute("optimization.status", search.status)
            # Preserve explicit nulls for indeterminate and infeasible proofs.
            record_data["optimization"] = search.model_dump(mode="json")
        return _OBJECT.validate_python(record_data, strict=True)


async def run_partition(
    command: PipelineCommand,
    step: PipelineStep,
    config: VisionConfig,
    engine: InferenceEngine,
    record: dict[str, JsonValue],
    data: object,
    params: Mapping[str, object],
    memo: Memo,
) -> dict[str, JsonValue]:
    """Fail closed on stale pins or withheld fields. Publish one event proposal."""
    lease, source, selector, model = _admit_input(
        command, step, config, record, params
    )
    try:
        plan = Plan.model_validate(params["partition"])
        scenario_model = None
        if "scenario" in params:
            _isolated(config, step)
            scenario_model = engine.scenario_model(model)
        if step.params.trigger == TriggerType.CRON:
            if (
                plan.discovery is None
                or command.payload.get("scheduled_for")
                != command.occurred_at.astimezone(UTC).isoformat()
            ):
                raise ValueError("Invalid discovery occurrence")
            record = {
                **record,
                "timestamp": command.occurred_at.astimezone(UTC).isoformat(),
            }
        elif "scheduled_for" in command.payload:
            raise ValueError("Unexpected timer")
        authoritative = plan.discovery is not None or data is None
        if authoritative:
            record = {
                key: value
                for key, value in record.items()
                if key
                in {"tenant_id", "storage_path", "timestamp", "record_id"}
            }
        manifest = (
            await read_partition_scope()
            if authoritative or _is_manifest(data)
            else None
        )
        plan, rows, control, prior = await run_admitted(
            model,
            partial(
                _prepare_input,
                data,
                manifest,
                plan,
                lease,
                selector,
                config,
                step,
            ),
        )
        if control:
            control.validate_mode(scenario_model is not None)
            if control.decision is not None:
                if not prior:
                    raise ValueError(
                        "Decision requires one pinned optimization"
                    )
                full = await control.apply_decision(
                    model, scenario_model, rows, command.occurred_at
                )
                return _publish(
                    command, source, record, config, step, prior[0], full
                )
        scope = digest(
            [
                command.tenant_id,
                command.pipeline,
                command.step,
                source,
                lease.generation_id,
                lease.source_revision,
                selector,
                lease.computation_scope or command.admission,
                lease.projection().model_dump(mode="json"),
            ]
        )
        spatial = (
            H3Projection()
            if any(axis.kind == "h3" for axis in plan.axes)
            else None
        )
        job = Job(plan, rows, spatial, memo, scope, prior=prior)
        report = await _predict_partition(engine, model, job, command.tenant_id)
        discovery = report.discovery
        full = _OBJECT.validate_python(
            {
                **report.model_dump(mode="json"),
                "pipeline": config.runtime_pipeline_id,
                "revision": config.runtime_revision_id,
                "step": step.step,
                "ontology": lease.ontology_id,
                "ontology_version": lease.ontology_version,
                "generation": lease.generation_id,
                "source_revision": lease.source_revision,
                "symbol": selector,
                "observed_ms": (
                    command.occurred_at - datetime(1970, 1, 1, tzinfo=UTC)
                )
                // timedelta(milliseconds=1),
            },
            strict=True,
        )
        if scenario_model is not None:
            full["scenario"] = await _scenario_result(
                model,
                params["scenario"],
                control,
                scenario_model,
                job,
                report,
                (
                    command.tenant_id,
                    config.runtime_pipeline_id,
                    config.runtime_revision_id,
                    step.step,
                    lease.generation_id,
                    lease.source_revision,
                    selector,
                ),
            )
        if discovery is not None:
            investigate = params.get("investigate", False)
            if not isinstance(investigate, bool):
                raise ValueError("Invalid investigation policy")
            full["investigate"] = investigate
        if control is not None and control.request_id is not None:
            full["request_id"] = str(control.request_id)
            if control.prior is not None:
                full["base_run"] = control.prior.get(
                    "base_run"
                ) or control.prior.get("run_id")
                full["parent_run"] = control.prior.get("run_id")
                if control.branches:
                    full["branch_runs"] = [
                        branch.get("run_id") for branch in control.branches
                    ]
    except (ValueError, ValidationError, OverflowError, RecursionError):
        raise CommandProcessingError("Invalid partition inference") from None
    return _publish(command, source, record, config, step, report, full)


def _publish(
    command: PipelineCommand,
    source: str,
    record: dict[str, JsonValue],
    config: VisionConfig,
    step: PipelineStep,
    report: Report,
    full: dict[str, JsonValue],
) -> dict[str, JsonValue]:
    """Reuse the same signed event, identity and byte quota for all run types."""
    full["run_id"] = digest(
        [command.tenant_id, source, record.get("record_id"), full]
    )
    encoded = orjson.dumps(full).decode()
    proposal: dict[str, JsonValue] = {
        "pipeline_id": config.runtime_pipeline_id,
        "step_id": step.step,
        "partition_report": encoded,
    }
    if len(orjson.dumps(proposal)) > 128 * 1024:
        raise CommandProcessingError("Partition report too large")
    return {
        "record": {
            **record,
            "record_id": full["run_id"],
            "gol_value": proposal,
        },
        "data": {
            "prediction": {"partition": full},
            "raw_modality": "data",
            "model_name": report.model,
            "model_version": report.version,
            "error": None,
        },
    }


def partition_event(
    config: VisionConfig,
    sink: PipelineStep,
    record: Mapping[str, JsonValue],
    data: JsonValue,
) -> bool:
    """Admit only reports from the direct, published partition producer."""
    if len(sink.input_from) != 1:
        return False
    producer = next(
        (node for node in config.pipeline if node.step == sink.input_from[0]),
        None,
    )
    if (
        producer is None
        or producer.type != StepType.INFERENCE.value
        or "partition" not in producer.params
    ):
        return False
    event = record.get("gol_value")
    if not isinstance(event, dict) or not isinstance(data, dict):
        raise CommandProcessingError("Missing partition event")
    prediction = data.get("prediction")
    report = (
        prediction.get("partition") if isinstance(prediction, dict) else None
    )
    if (
        not isinstance(report, dict)
        or not isinstance(run := report.get("run_id"), str)
        or len(run) != 64
        or any(c not in "0123456789abcdef" for c in run)
        or run != record.get("record_id")
        or not producer.ontology_required
        or not sink.ontology_required
        or not producer.model
        or ("scenario" in report) != ("scenario" in producer.params)
        or report.get("model") != producer.model
        or report.get("revision") != config.runtime_revision_id
        or report.get("pipeline") != config.runtime_pipeline_id
        or report.get("step") != producer.step
        or event.get("pipeline_id") != config.runtime_pipeline_id
        or event.get("step_id") != producer.step
        or not isinstance(encoded := event.get("partition_report"), str)
        or len(orjson.dumps(event)) > 128 * 1024
        or _OBJECT.validate_json(encoded, strict=True) != report
        or producer.params.get("gol_transfer_symbol_key")
        != (sink.params.model_extra or {}).get("gol_event_symbol_key")
    ):
        raise CommandProcessingError("Unbound partition event")
    return True
