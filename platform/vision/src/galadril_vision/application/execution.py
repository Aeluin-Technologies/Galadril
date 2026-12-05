"""Command admission and execution without backend or transport dependencies."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Protocol

from galadril_ontology import (
    GolBlockContract,
    GolDenied,
    GolError,
    GolRequest,
    GolUnavailable,
    source_object_id,
)
from galadril_pipeline.config import PipelineStep
from galadril_pipeline.events import Failure, PipelineCommand
from galadril_pipeline.telemetry_contract import ErrorCode, VisionPhase
from pydantic import JsonValue

from galadril_vision.application.errors import CommandProcessingError
from galadril_vision.application.ontology import ontology_contract


class StepHandler(Protocol):
    """Runs a published step after the application has admitted its command."""

    async def execute(
        self, command: PipelineCommand, step: PipelineStep
    ) -> dict[str, JsonValue]: ...


class OntologyAdmission(Protocol):
    """Retains a command's ontology context for the duration of execution."""

    def bind(
        self,
        request: GolRequest,
        contract: GolBlockContract,
        *,
        admission: str | None,
    ) -> AbstractAsyncContextManager[object]: ...


@dataclass(frozen=True, slots=True)
class ExecutionRoute:
    """Carries trusted composition inputs, never values selected by a payload."""

    execution_id: str
    tenant_id: str | None
    pipeline_id: str
    revision_id: str
    steps: tuple[PipelineStep, ...]
    handlers: Mapping[str, StepHandler]


@dataclass(frozen=True, slots=True)
class _BoundStep:
    step: PipelineStep
    handler: StepHandler


@dataclass(frozen=True, slots=True)
class _BoundRoute:
    tenant_id: str | None
    pipeline_id: str
    revision_id: str
    steps: Mapping[str, _BoundStep]


def _gol_failure(error: GolError, phase: VisionPhase) -> Failure:
    """Translate the diagnostic while retaining upstream occurrence identity."""
    if isinstance(error, GolUnavailable):
        code = ErrorCode.UNAVAILABLE
    elif isinstance(error, GolDenied):
        code = ErrorCode.ACCESS_DENIED
    else:
        code = ErrorCode.INTERNAL

    occurrence_id = error.occurrence_id
    if occurrence_id is None:
        return Failure(code=code, phase=phase)

    if error.diagnostic_code is not None:
        try:
            code = ErrorCode(error.diagnostic_code)
        except ValueError:
            # A newer host can report a code this worker does not recognize.
            pass

    return Failure(code=code, phase=phase, occurrence_id=occurrence_id)


async def execute_bound_step(
    command: PipelineCommand,
    *,
    step: PipelineStep,
    invoke: Callable[
        [PipelineCommand, PipelineStep], Awaitable[dict[str, JsonValue]]
    ],
    ontology: OntologyAdmission,
    pipeline_id: str,
    revision_id: str,
) -> dict[str, JsonValue]:
    """Run an admitted step in its live Gateway-backed ontology scope.

    The caller owns tenant, execution identity, step and resource admission.
    The immutable publication supplies the handler and the ontology identity.
    """
    record = command.payload.get("record")
    if not isinstance(record, dict):
        raise CommandProcessingError("GOL source object unavailable")
    try:
        source_scope = source_object_id(
            record.get("storage_path"), command.tenant_id
        )
    except ValueError:
        raise CommandProcessingError("GOL source object unavailable") from None
    request = GolRequest(
        tenantId=command.tenant_id,
        sourceObjectId=source_scope,
        pipelineId=pipeline_id,
        pipelineRevisionId=revision_id,
        blockId=command.step,
    )
    phase = VisionPhase.RUNTIME_OPEN
    try:
        async with ontology.bind(
            request,
            ontology_contract(step),
            admission=command.admission,
        ):
            phase = VisionPhase.HANDLER
            return await invoke(command, step)
    except GolError as error:
        failure = _gol_failure(error, phase)
        raise CommandProcessingError(
            failure.code.value, failure=failure
        ) from error


class PipelineExecutor:
    """Compiles admission once so commands use constant-time lookups."""

    __slots__ = ("_routes", "_ontology_runtime")

    def __init__(
        self,
        routes: Sequence[ExecutionRoute],
        *,
        ontology_runtime: OntologyAdmission | None = None,
    ) -> None:
        """Rejects ambiguous or incomplete compositions before accepting work."""
        if not routes:
            raise ValueError("At least one execution route is required")
        self._routes: dict[str, _BoundRoute] = {}
        self._ontology_runtime = ontology_runtime
        for route in routes:
            if route.execution_id in self._routes:
                raise ValueError("Pipeline execution identities must be unique")
            steps = {step.step: step for step in route.steps}
            if len(steps) != len(route.steps):
                raise ValueError("Published step identities must be unique")
            if steps.keys() != route.handlers.keys():
                raise ValueError(
                    "Step handler bindings must match published steps"
                )
            self._routes[route.execution_id] = _BoundRoute(
                tenant_id=route.tenant_id,
                pipeline_id=route.pipeline_id,
                revision_id=route.revision_id,
                steps={
                    name: _BoundStep(
                        step.model_copy(deep=True), route.handlers[name]
                    )
                    for name, step in steps.items()
                },
            )

    async def process(self, command: PipelineCommand) -> dict[str, JsonValue]:
        """Binds ontology only after validating the complete execution route."""
        route = self._routes.get(command.pipeline)
        if route is None or (
            route.tenant_id is not None and command.tenant_id != route.tenant_id
        ):
            raise CommandProcessingError(
                "Command does not match a loaded tenant or revision"
            )
        binding = route.steps.get(command.step)
        if binding is None:
            raise CommandProcessingError(
                f"Unknown configured step: '{command.step}'"
            )
        if command.step_type is not binding.step.type:
            raise CommandProcessingError(
                f"Command step type '{command.step_type}' does not match '{binding.step.type}'"
            )
        if self._ontology_runtime is None:
            raise CommandProcessingError(
                "GOL runtime admission is required",
                code=ErrorCode.UNAVAILABLE,
                phase=VisionPhase.RUNTIME_OPEN,
            )
        return await execute_bound_step(
            command,
            step=binding.step,
            invoke=binding.handler.execute,
            ontology=self._ontology_runtime,
            pipeline_id=route.pipeline_id,
            revision_id=route.revision_id,
        )
