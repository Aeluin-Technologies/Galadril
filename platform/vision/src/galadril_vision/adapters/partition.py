"""Adapt an admitted raw observation array to a GOL-bound scientific job."""

from abc import abstractmethod
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Annotated, Literal, Protocol
from uuid import UUID

import orjson
from galadril_inference.common.types import PredictionRequest
from galadril_inference.core.engine import InferenceEngine
from galadril_inference.partition.contracts import Plan, Report, Snapshot
from galadril_inference.partition.execution import Job, Memo, digest
from galadril_ontology import (
    GolLease,
    active_gol_lease,
    active_gol_source_object_id,
    read_partition_scope,
    source_object_id,
)
from galadril_pipeline.config import PipelineStep, StepType
from galadril_pipeline.events import PipelineCommand
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from opentelemetry import trace
from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter

from galadril_vision.adapters.inference import (
    predict_with_admission,
    run_admitted,
)
from galadril_vision.application.errors import CommandProcessingError
from galadril_vision.common.config import VisionConfig
from galadril_vision.identity.licorne import H3Projection

_ROWS = TypeAdapter(
    Annotated[list[dict[str, JsonValue]], Field(min_length=1, max_length=16384)]
)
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
    request_id: UUID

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


class _RowValidator(Protocol):
    @abstractmethod
    def validate(self, instance: object, /) -> None:
        """Raise a schema validation error for an inadmissible GOL row."""


def _validator(schema: dict[str, JsonValue]) -> _RowValidator:
    return Draft202012Validator(schema)


def _cell(value: JsonValue, field: JsonValue) -> JsonValue:
    """Decode only identities and exact numbers already checked by GOL's schema."""
    kind = field.get("type") if isinstance(field, dict) else None
    if not isinstance(kind, str):
        raise ValueError("Missing GOL field type")
    if kind.startswith("Option<"):
        kind = kind[7:-1]
    if isinstance(value, str) and kind in (
        "I8",
        "I16",
        "I32",
        "I64",
        "I128",
        "U8",
        "U16",
        "U32",
        "U64",
        "U128",
    ):
        return int(value)
    if kind.startswith("Ref<") and isinstance(value, dict):
        return value.get("id")
    if kind.startswith("List<Ref<") and isinstance(value, list):
        return [
            item.get("id") if isinstance(item, dict) else None for item in value
        ]
    return value


def _snapshot(
    data: object, plan: Plan, lease: GolLease, selector: str
) -> Snapshot:
    symbol = lease.symbol(selector)
    schema = lease.schemas.get(selector)
    if not symbol or not schema or not plan.fields <= symbol.properties.keys():
        raise ValueError("Missing GOL projection")
    if isinstance(data, str):
        data = data.encode()
    if not isinstance(data, bytes) or len(data) > 4_194_304:
        raise ValueError("Invalid source size")
    rows = _ROWS.validate_json(data, strict=True)
    validator = _validator(schema)
    fields = sorted(plan.fields)
    for index, row in enumerate(rows):
        if not row.keys() <= symbol.properties.keys():
            raise ValueError("Unauthorized property")
        validator.validate(row)
        rows[index] = {
            name: _cell(row.get(name), symbol.properties[name])
            for name in fields
        }
    return Snapshot.model_validate(rows)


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
    return plan, _snapshot(data, plan, lease, selector), control, prior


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
    try:
        plan = Plan.model_validate(params["partition"])
        manifest = await read_partition_scope() if _is_manifest(data) else None
        plan, rows, control, prior = await run_admitted(
            step.model,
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
        with trace.get_tracer(__name__).start_as_current_span(
            "vision.inference.partition",
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            prediction = await predict_with_admission(
                engine,
                PredictionRequest(
                    model_name=step.model, features={"partition_job": job}
                ),
            )
            report = Report.model_validate(
                prediction.prediction.get("partition")
            )
            if report.model != step.model or report.version != plan.version:
                raise ValueError("Model identity mismatch")
            span.set_attribute("partition.count", len(report.nodes))
            span.set_attribute("partition.reused", memo.hits)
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
        if control is not None:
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
        full["run_id"] = digest(
            [command.tenant_id, source, record.get("record_id"), full]
        )
    except (ValueError, ValidationError, OverflowError, RecursionError):
        raise CommandProcessingError("Invalid partition inference") from None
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
        or ("run_id" in report and report["run_id"] != record.get("record_id"))
        or not producer.ontology_required
        or not sink.ontology_required
        or not producer.model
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
