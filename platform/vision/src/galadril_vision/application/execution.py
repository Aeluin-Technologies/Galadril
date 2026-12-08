"""Per-step execution under a gateway-backed ontology admission."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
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
