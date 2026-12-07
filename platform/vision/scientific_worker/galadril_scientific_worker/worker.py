"""Bind one existing scientific implementation to a provisioned worker."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from contextvars import copy_context
from functools import partial
from pathlib import Path
from typing import Annotated, Protocol
from uuid import UUID

from galadril_inference.core.engine import InferenceEngine
from galadril_ontology import GatewayGolClient, GolRuntimeManager
from galadril_ontology.runtime import RuntimeGateway
from galadril_pipeline.config import (
    PipelineConfig,
    PipelineStep,
    RoutingStrategy,
    StepType,
)
from galadril_pipeline.events import Failure, PipelineCommand
from galadril_pipeline.telemetry_contract import ErrorCode, VisionPhase
from galadril_plugins import PluginRegistry, PluginScope
from galadril_vision.adapters.builtin import BuiltinStepAdapter
from galadril_vision.adapters.memory import MemorySink
from galadril_vision.application.errors import execution_failure
from galadril_vision.application.execution import (
    StepHandler,
    execute_bound_step,
)
from galadril_vision.common.config import VisionConfig
from galadril_vision.common.pipelines import load_published_pipeline
from galadril_vision.connectors.postgres.fence import (
    ExecutionFence,
    ExecutionFenceLost,
)
from pydantic import BaseModel, ConfigDict, Field, JsonValue
from structlog.contextvars import bound_contextvars

from galadril_scientific_worker.causal_step import CausalStep
from galadril_scientific_worker.profiles import WorkerProfile
from galadril_scientific_worker.regex_branch import RegexBranchClassifier
from galadril_scientific_worker.slm_branch import SlmBranchClassifier

NO_MODEL = "no-model"

_SUPPORTED = frozenset(
    {
        StepType.ALGORITHM,
        StepType.CAUSAL,
        StepType.INFERENCE,
        StepType.RESOLVE,
        StepType.ROUTE,
        StepType.SINK,
    }
)

# These packaged algorithms only transform the admitted payload. Catalog
# membership alone does not grant a worker permission to run external effects.
_READ_ONLY_ALGORITHMS = frozenset(
    {"law.algorithm.dossier", "utils.algorithm.email"}
)


class WorkerBindingError(ValueError):
    """The request or publication does not match the provisioned capability."""


def _bind_algorithm(
    profile: WorkerProfile, publication: PipelineConfig, step: PipelineStep
) -> StepHandler:
    if (
        step.capability_id not in _READ_ONLY_ALGORITHMS
        or step.capability_version is None
        or step.model is not None
    ):
        raise WorkerBindingError("Profile capability is unsupported")

    origin = step.origin
    scope = PluginScope(
        profile.tenant_id,
        origin.pipeline_id if origin else profile.pipeline_id,
        origin.revision_id if origin else profile.revision_id,
        profile.execution_id,
    )
    selected = tuple(
        dict.fromkeys(
            item.capability_id
            for item in (*publication.sources, *publication.pipeline)
            if item.capability_id is not None
        )
    )
    try:
        return PluginRegistry.discover().handler(
            scope, step, selected_ids=selected
        )
    except ValueError:
        raise WorkerBindingError("Profile capability is unavailable") from None


class WorkerGateway(RuntimeGateway, Protocol):
    """Gateway capabilities and transport lifetime for one worker process."""

    async def close(self) -> None: ...


class _TransportFence(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, hide_input_in_errors=True
    )

    lease_token: Annotated[
        str,
        Field(
            repr=False,
            pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
        ),
    ]


class _FencedInput(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, hide_input_in_errors=True
    )

    command: PipelineCommand
    execution_fence: _TransportFence = Field(repr=False)


class PublishedWorker:
    """A serial, process-local worker pinned to one trusted scientific step."""

    def __init__(
        self,
        profile: WorkerProfile,
        config: VisionConfig,
        gateway: WorkerGateway,
    ) -> None:
        """Bind an immutable Registry snapshot to actor-owned resources."""
        if (
            config.runtime_tenant_id != profile.tenant_id
            or config.runtime_pipeline_id != profile.pipeline_id
            or config.runtime_revision_id != profile.revision_id
            or config.name != profile.execution_id
        ):
            raise WorkerBindingError(
                "Profile publication identity does not match"
            )

        config = config.model_copy(deep=True)
        publication = config.to_pipeline_config()
        step = next(
            (
                candidate
                for candidate in publication.pipeline
                if candidate.step == profile.step_id
            ),
            None,
        )
        if step is None or step.type not in _SUPPORTED:
            raise WorkerBindingError("Profile step is unsupported")
        if step.type is StepType.ROUTE and step.routing not in {
            RoutingStrategy.REGEX,
            RoutingStrategy.SLM,
        }:
            raise WorkerBindingError("Profile route is unsupported")
        if (
            step.type is not StepType.ALGORITHM
            and step.capability_id is not None
            and not (
                step.capability_id.startswith("core.")
                and PluginRegistry.discover().validate_builtin(step)
            )
        ):
            raise WorkerBindingError("Profile capability is unsupported")
        if step.type is StepType.INFERENCE and step.model is None:
            raise WorkerBindingError("Profile does not bind an inference model")

        self._profile = profile
        self._step = step
        self._gateway = gateway
        self._ontology = GolRuntimeManager(gateway)
        self._requires_fence = step.type in {
            StepType.CAUSAL,
            StepType.SINK,
        } or (
            step.type is StepType.RESOLVE and config.identity_resolution.enabled
        )
        self._adapter: StepHandler | CausalStep
        if step.type is StepType.ALGORITHM:
            self._adapter = _bind_algorithm(profile, publication, step)
        elif step.type is StepType.CAUSAL:
            self._adapter = CausalStep(config)
        elif step.capability_id == "core.output.hipporag2":
            self._adapter = MemorySink(config)
        elif step.type is StepType.ROUTE:
            try:
                self._adapter = (
                    SlmBranchClassifier(step, config.connectors.scribe_endpoint)
                    if step.routing is RoutingStrategy.SLM
                    else RegexBranchClassifier(step)
                )
            except ValueError:
                raise WorkerBindingError("Profile route is invalid") from None
        else:
            self._adapter = BuiltinStepAdapter(config)
        self._runner = asyncio.Runner()
        self._engine: InferenceEngine | None = None
        self._loaded = False
        self._draining = False
        self._closed = False

    @classmethod
    def from_registry(
        cls, profile: WorkerProfile, connectors_path: Path
    ) -> PublishedWorker:
        """Resolve the pinned publication using only operator-owned credentials."""
        config = VisionConfig.from_yaml(str(connectors_path))
        with asyncio.Runner() as runner:
            publication = runner.run(
                load_published_pipeline(
                    config,
                    profile.tenant_id,
                    profile.pipeline_id,
                    profile.revision_id,
                )
            )
        return cls(
            profile,
            publication,
            GatewayGolClient(
                publication.gol_gateway_endpoint,
                worker_key_path=publication.gol_worker_key_path,
            ),
        )

    def load(self, model: str) -> None:
        """Load exactly the artifact configured by the pinned publication."""
        if self._draining:
            raise WorkerBindingError("Worker is draining")
        expected = (
            self._step.model
            if self._step.type is StepType.INFERENCE
            else NO_MODEL
        )
        if model != expected:
            raise WorkerBindingError(
                "Model is outside the provisioned capability"
            )
        if self._loaded:
            return

        if self._step.type is StepType.INFERENCE and isinstance(
            self._adapter, BuiltinStepAdapter
        ):
            self._engine = self._runner.run(
                self._adapter.prepare_inference_model(self._step)
            )
        self._loaded = True

    def execute(
        self, entrypoint: str, payload: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        """Run one Gateway-admitted invocation and return a closed outcome."""
        if (
            not self._loaded
            or self._draining
            or entrypoint != self._profile.step_id
        ):
            raise WorkerBindingError(
                "Entrypoint is outside the loaded capability"
            )
        fenced = (
            _FencedInput.model_validate(payload)
            if self._requires_fence
            else None
        )
        command = (
            fenced.command
            if fenced
            else PipelineCommand.model_validate(payload)
        )
        if (
            command.tenant_id != self._profile.tenant_id
            or command.pipeline != self._profile.execution_id
            or command.step != self._profile.step_id
            or command.step_type is not self._step.type
        ):
            raise WorkerBindingError(
                "Command scope does not match the capability"
            )

        invoke: Callable[
            [PipelineCommand, PipelineStep], Awaitable[dict[str, JsonValue]]
        ]
        if fenced is not None:
            if not isinstance(
                self._adapter, (BuiltinStepAdapter, CausalStep, MemorySink)
            ):
                raise WorkerBindingError("Profile has no fenced adapter")
            if command.admission is None:
                raise WorkerBindingError(
                    "Fenced command has no Gateway admission"
                )

            execution_fence = ExecutionFence.for_command(
                tenant_id=self._profile.tenant_id,
                pipeline_identity=self._profile.execution_id,
                publication_revision=self._profile.revision_id,
                step=self._profile.step_id,
                command_id=command.event_id,
                attempt=command.attempt,
                lease_token=UUID(fenced.execution_fence.lease_token),
                admission=command.admission,
            )
            invoke = partial(
                self._adapter.execute, execution_fence=execution_fence
            )
        elif isinstance(self._adapter, CausalStep):
            raise WorkerBindingError(
                "Causal calculation requires an execution fence"
            )
        else:
            invoke = self._adapter.execute

        with bound_contextvars(
            pipeline=command.pipeline,
            step=command.step,
            entity_id=command.entity_id,
        ):
            try:
                output = self._runner.run(
                    execute_bound_step(
                        command,
                        step=self._step,
                        invoke=invoke,
                        ontology=self._ontology,
                        pipeline_id=self._profile.pipeline_id,
                        revision_id=self._profile.revision_id,
                    ),
                    context=copy_context(),
                )
            except Exception as error:
                failure = (
                    Failure(
                        code=ErrorCode.CONCURRENT_CONFLICT,
                        phase=VisionPhase.HANDLER,
                    )
                    if isinstance(error, ExecutionFenceLost)
                    else execution_failure(error, VisionPhase.EXECUTE)
                )
                return {
                    "type": "failed",
                    "failure": {
                        "code": failure.code.value,
                        "phase": failure.phase.value,
                        "occurrence_id": str(failure.occurrence_id),
                    },
                }
        return {"type": "completed", "output": output}

    def drain(self) -> None:
        """Join native work and revoke any subsequent use before retirement."""
        if self._closed:
            return
        self._draining = True
        self._runner.run(self._close_resources())
        self._runner.close()
        self._closed = True

    async def _close_resources(self) -> None:
        # Keep draining on a later request if any resource failed to close.
        async with AsyncExitStack() as stack:
            stack.push_async_callback(self._gateway.close)
            if isinstance(
                self._adapter,
                (
                    BuiltinStepAdapter,
                    CausalStep,
                    MemorySink,
                    SlmBranchClassifier,
                ),
            ):
                stack.push_async_callback(self._adapter.close)
            if self._engine is not None and self._step.model is not None:
                await asyncio.to_thread(
                    self._engine.unload_model, self._step.model
                )
                self._engine = None
