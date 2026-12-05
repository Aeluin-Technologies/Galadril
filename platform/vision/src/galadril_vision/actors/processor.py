"""Ray composition root for application execution and built-in adapters."""

from __future__ import annotations

import gc
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

import structlog
from galadril_ontology import GolRuntimeManager
from galadril_pipeline.config import PipelineStep
from galadril_pipeline.events import PipelineCommand, ResourceClass
from galadril_plugins import PluginRegistry, PluginScope
from pydantic import JsonValue
from structlog.stdlib import get_logger

from galadril_vision.adapters.builtin import BuiltinAdapterFactory
from galadril_vision.application.errors import (
    CommandProcessingError as CommandProcessingError,
)
from galadril_vision.application.execution import (
    ExecutionRoute,
    PipelineExecutor,
    StepHandler,
)
from galadril_vision.common.config import VisionConfig

logger = get_logger(__name__)

type HandlerFactory = Callable[[VisionConfig], Mapping[str, StepHandler]]


@dataclass(frozen=True, slots=True)
class _RoutePlan:
    """Trusted configuration and capability scopes before adapter allocation."""

    snapshot: VisionConfig
    revision_id: str
    steps: tuple[PipelineStep, ...]
    plugin_steps: tuple[tuple[PluginScope, PipelineStep], ...]
    capability_ids: tuple[str, ...]

    def bind(
        self, factory: HandlerFactory, registry: PluginRegistry
    ) -> ExecutionRoute:
        execution_id = self.snapshot.name
        tenant_id = self.snapshot.runtime_tenant_id
        pipeline_id = self.snapshot.ontology_pipeline_id
        handlers = dict(factory(self.snapshot))
        for scope, step in self.plugin_steps:
            handlers[step.step] = registry.handler(
                scope, step, selected_ids=self.capability_ids
            )

        return ExecutionRoute(
            execution_id=execution_id,
            tenant_id=tenant_id,
            pipeline_id=pipeline_id,
            revision_id=self.revision_id,
            steps=self.steps,
            handlers=handlers,
        )


def _snapshot_routes(
    config: VisionConfig | Sequence[VisionConfig],
) -> tuple[VisionConfig, ...]:
    configs = (config,) if isinstance(config, VisionConfig) else config
    snapshots = tuple(item.model_copy(deep=True) for item in configs)
    if not snapshots:
        raise ValueError("At least one execution route is required")
    if len({item.name for item in snapshots}) != len(snapshots):
        raise ValueError("Pipeline execution identities must be unique")
    return snapshots


def _plan_route(snapshot: VisionConfig, registry: PluginRegistry) -> _RoutePlan:
    pipeline = snapshot.to_pipeline_config()
    revision_id = snapshot.runtime_revision_id or snapshot.name
    capability_ids = tuple(
        dict.fromkeys(
            item.capability_id
            for item in (*pipeline.sources, *pipeline.pipeline)
            if item.capability_id is not None
        )
    )
    for source in pipeline.sources:
        if source.capability_id is not None:
            registry.validate_input(source.capability_id, source)

    plugin_steps: list[tuple[PluginScope, PipelineStep]] = []
    tenant_id = snapshot.runtime_tenant_id
    for step in pipeline.pipeline:
        capability_id = step.capability_id
        if capability_id is None or (
            capability_id.startswith("core.")
            and registry.validate_builtin(step)
        ):
            continue
        if tenant_id is None:
            raise ValueError("Plugin steps require a trusted tenant identity")

        origin = step.origin
        scope = PluginScope(
            tenant_id,
            origin.pipeline_id if origin else snapshot.ontology_pipeline_id,
            origin.revision_id if origin else revision_id,
            snapshot.name,
        )
        plugin_steps.append((scope, step))

    return _RoutePlan(
        snapshot,
        revision_id,
        tuple(pipeline.pipeline),
        tuple(plugin_steps),
        capability_ids,
    )


def _release_gpu_cache() -> None:
    """Release unused device allocations without obscuring a command outcome."""
    try:
        import torch

        torch.cuda.empty_cache()
    except ImportError:
        logger.warning("ray_actor_gpu_cache_cleanup_unavailable")
    except Exception as error:
        logger.warning(
            "ray_actor_gpu_cache_cleanup_failed",
            error_type=type(error).__name__,
        )


class VisionCommandProcessor:
    """Keeps transport cleanup outside replaceable step implementations."""

    __slots__ = ("_executor",)

    def __init__(
        self,
        config: VisionConfig | Sequence[VisionConfig],
        *,
        ontology_runtime: GolRuntimeManager | None = None,
        handler_factory: HandlerFactory | None = None,
        plugins: PluginRegistry | None = None,
    ) -> None:
        """Validate route identities and capability scopes before binding adapters."""
        snapshots = _snapshot_routes(config)
        registry = plugins if plugins is not None else PluginRegistry.discover()
        plans = tuple(_plan_route(snapshot, registry) for snapshot in snapshots)
        factory = (
            handler_factory
            if handler_factory is not None
            else BuiltinAdapterFactory()
        )
        self._executor = PipelineExecutor(
            tuple(plan.bind(factory, registry) for plan in plans),
            ontology_runtime=ontology_runtime,
        )

    async def process(self, command: PipelineCommand) -> dict[str, JsonValue]:
        """Preserves mandatory request cleanup for every injected handler."""
        try:
            return await self._executor.process(command)
        finally:
            self._sanitize(command)

    @staticmethod
    def _sanitize(command: PipelineCommand) -> None:
        """Drops request-local state without destroying reusable backend pools."""
        structlog.contextvars.clear_contextvars()
        collected: int | None = None
        try:
            collected = gc.collect()
        except Exception as error:
            logger.warning(
                "ray_actor_gc_cleanup_failed", error_type=type(error).__name__
            )

        if command.resource_class is ResourceClass.GPU:
            _release_gpu_cache()

        logger.debug(
            "ray_actor_command_sanitized",
            collected_objects=collected,
            resource_class=command.resource_class.value,
        )
