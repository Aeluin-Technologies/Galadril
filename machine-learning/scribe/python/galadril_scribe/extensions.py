"""Trusted tool composition keeps deployment code out of model arguments."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from hashlib import sha256
from time import monotonic
from typing import Self, TypeIs

from galadril_pipeline.capabilities import (
    Capability,
    CapabilityCatalog,
    CapabilityKind,
    CapabilityTarget,
)
from opentelemetry import trace
from opentelemetry.trace import StatusCode
from pydantic_ai import RunContext
from pydantic_ai.exceptions import (
    AgentRunError,
    ApprovalRequired,
    CallDeferred,
    ModelRetry,
    ToolFailed,
    ToolRetryError,
    UserError,
)
from pydantic_ai.toolsets import AbstractToolset, FunctionToolset
from pydantic_ai.toolsets.abstract import ToolsetTool
from pydantic_ai.toolsets.wrapper import WrapperToolset
from structlog.stdlib import get_logger

from galadril_scribe.dependencies import Dependencies
from galadril_scribe.errors import ToolFailure, UnavailableToolResult
from galadril_scribe.workflows import WorkflowToolset


class MediatedToolset(FunctionToolset[Dependencies]):
    """Registered adapters exchange authority through Gateway before MCP calls."""

    replayable_names: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ToolExtension:
    """Factories create run-owned toolsets without receiving delegated credentials."""

    capability: Capability
    factory: Callable[[], AbstractToolset[Dependencies]]

    def __post_init__(self) -> None:
        if (
            self.capability.kind
            not in {CapabilityKind.MCP, CapabilityKind.ALGORITHM}
            or CapabilityTarget.SCRIBE not in self.capability.targets
            or self.capability.execution != "registered"
        ):
            raise ValueError("Scribe extensions must be MCP or algorithm tools")


_TOOL_TIMEOUT_SECONDS = 30.0
_TOOL_RECOVERY_SECONDS = 15.0
logger = get_logger(__name__)


def _is_exception_group(
    error: BaseException,
) -> TypeIs[BaseExceptionGroup[BaseException]]:
    return isinstance(error, BaseExceptionGroup)


def failure_types(error: BaseException) -> tuple[str, ...]:
    """Expose bounded leaf categories without logging private exception messages."""
    pending = [error]
    result: list[str] = []
    visits = 0
    while pending and visits < 32 and len(result) < 8:
        current = pending.pop()
        visits += 1
        if _is_exception_group(current):
            pending.extend(reversed(current.exceptions[: 32 - visits]))
        else:
            name = type(current).__name__
            if name not in result:
                result.append(name)
    return tuple(result)


async def _available_result(invocation: Awaitable[object]) -> object:
    """Convert the adapter's unavailability sentinel into a recoverable failure."""
    value = await invocation
    if isinstance(value, UnavailableToolResult):
        raise ToolFailure("Tool reported unavailability")
    return value


def _prefix(identifier: str) -> str:
    """Reserve 31 characters for a local name and one separator in a 64-character tool ID.

    Discovery, delegation and replay must agree on one namespace per extension.
    The registry rejects collisions after shortening and normalization.
    """
    prefix = identifier.replace(".", "_").replace("-", "_")
    if len(prefix) <= 32:
        return prefix
    digest = sha256(identifier.encode()).hexdigest()[:12]
    return f"{prefix[:19]}_{digest}"


@dataclass(slots=True)
class _Availability:
    entered: bool = False
    unavailable: bool = False
    retry_at: float = 0.0
    disabled: dict[str, float] = field(default_factory=dict)


@dataclass(slots=True)
class AvailableToolset(WrapperToolset[Dependencies]):
    """Keep optional failures local to one run while preserving native control flow."""

    capability_id: str
    timeout_seconds: float | None = None
    reconnect_after_failure: bool = False
    _state: _Availability = field(default_factory=_Availability)
    _factory: Callable[[], AbstractToolset[Dependencies]] | None = None

    def record_discovery_failure(self, error: Exception) -> None:
        """Mark this run's toolset unavailable while its recovery delay elapses."""
        self._state.unavailable = True
        self._state.retry_at = monotonic() + _TOOL_RECOVERY_SECONDS
        logger.warning(
            "scribe.tool.discovery_failed",
            capability_id=self.capability_id,
            error_type=type(error).__name__,
        )

    async def __aenter__(self) -> Self:
        if self._state.entered or (
            self._state.unavailable and monotonic() < self._state.retry_at
        ):
            return self
        try:
            if self._state.unavailable and self._factory is not None:
                self.wrapped = self._factory()
            async with asyncio.timeout(
                self.timeout_seconds or _TOOL_TIMEOUT_SECONDS
            ):
                await self.wrapped.__aenter__()
            self._state.entered = True
            self._state.unavailable = False
        except (AgentRunError, UserError):
            raise
        except Exception as error:
            self.record_discovery_failure(error)
        return self

    async def __aexit__(self, *args: object) -> bool | None:
        if not self._state.entered:
            return False
        cancelled = len(args) > 1 and isinstance(
            args[1], asyncio.CancelledError
        )
        try:
            handled = await self.wrapped.__aexit__(*args)
            return False if cancelled else handled
        except (AgentRunError, UserError) as error:
            if not cancelled:
                raise
            self.record_discovery_failure(error)
            return False
        except Exception as error:
            self.record_discovery_failure(error)
            return False
        finally:
            self._state.entered = False

    async def get_tools(
        self, ctx: RunContext[Dependencies]
    ) -> dict[str, ToolsetTool[Dependencies]]:
        if self._state.unavailable and monotonic() >= self._state.retry_at:
            await self.__aexit__(None, None, None)
            await self.__aenter__()
        if not self._state.unavailable:
            try:
                async with asyncio.timeout(
                    self.timeout_seconds or _TOOL_TIMEOUT_SECONDS
                ):
                    tools = await self.wrapped.get_tools(ctx)
                if not self._state.disabled:
                    return tools
                now = monotonic()
                for name, retry_at in tuple(self._state.disabled.items()):
                    if retry_at <= now:
                        del self._state.disabled[name]
                return {
                    name: tool
                    for name, tool in tools.items()
                    if name not in self._state.disabled
                }
            except (AgentRunError, UserError):
                raise
            except Exception as error:
                self.record_discovery_failure(error)
        if ctx.deps.warning is not None:
            await ctx.deps.warning("tool")
        return {}

    def _instruction_children(self) -> Sequence[AbstractToolset[Dependencies]]:
        return () if self._state.unavailable else (self.wrapped,)

    async def call_tool(
        self,
        name: str,
        tool_args: dict[str, object],
        ctx: RunContext[Dependencies],
        tool: ToolsetTool[Dependencies],
    ) -> object:
        retry_at = self._state.disabled.get(name)
        if self._state.unavailable or (
            retry_at is not None and retry_at > monotonic()
        ):
            raise ToolFailed(
                "This operation is unavailable. Continue with other authorized tools and do not assume success."
            )
        with trace.get_tracer("galadril.scribe").start_as_current_span(
            "scribe.extension.call",
            attributes={"capability.id": self.capability_id},
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            try:
                async with asyncio.timeout(
                    self.timeout_seconds or _TOOL_TIMEOUT_SECONDS
                ):
                    return await _available_result(
                        self.wrapped.call_tool(name, tool_args, ctx, tool)
                    )
            except (
                AgentRunError,
                ApprovalRequired,
                CallDeferred,
                UserError,
            ):
                raise
            except Exception as error:
                # MCP retries describe upstream failures; native retries also repair tool input.
                if (
                    isinstance(error, (ModelRetry, ToolRetryError))
                    and not self.reconnect_after_failure
                ):
                    raise
                self._state.disabled[name] = (
                    monotonic() + _TOOL_RECOVERY_SECONDS
                )
                if self.reconnect_after_failure:
                    self._state.unavailable = True
                    self._state.retry_at = self._state.disabled[name]
                span.set_status(StatusCode.ERROR)
                logger.warning(
                    "scribe.extension.failed",
                    capability_id=self.capability_id,
                    error_type=type(error).__name__,
                    error_types=failure_types(error),
                )
                if ctx.deps.warning is not None:
                    await ctx.deps.warning("tool")
                raise ToolFailed(
                    "The operation is unavailable or incomplete. Do not retry it automatically "
                    "or assume success. Continue with independent authorized steps and "
                    "explain what could not be completed."
                ) from None


class ToolRegistry:
    """Validates selections before constructing any external service clients."""

    __slots__ = ("_extensions", "_catalog", "capabilities")

    def __init__(self, extensions: Sequence[ToolExtension]) -> None:
        self._extensions = {item.capability.id: item for item in extensions}
        if len(self._extensions) != len(extensions):
            raise ValueError("Extension IDs must be unique")
        if len({_prefix(item.capability.id) for item in extensions}) != len(
            extensions
        ):
            raise ValueError("Extension tool prefixes must be unique")
        self.capabilities = tuple(
            item.capability.model_copy(deep=True) for item in extensions
        )
        self._catalog = CapabilityCatalog(capabilities=self.capabilities)

    def validate(
        self, identifiers: tuple[str, ...], *, model: str | None = None
    ) -> None:
        self._catalog.validate_selection(
            identifiers, target=CapabilityTarget.SCRIBE, model=model
        )

    def toolsets(
        self, identifiers: tuple[str, ...], *, model: str | None = None
    ) -> list[AbstractToolset[Dependencies]]:
        self.validate(identifiers, model=model)
        result: list[AbstractToolset[Dependencies]] = []
        for identifier in identifiers:
            factory = self._extensions[identifier].factory
            try:
                wrapped = factory()
                bounded = AvailableToolset(
                    wrapped,
                    identifier,
                    timeout_seconds=86400
                    if isinstance(wrapped, WorkflowToolset)
                    else None,
                    reconnect_after_failure=self._extensions[
                        identifier
                    ].capability.kind
                    is CapabilityKind.MCP,
                    _factory=factory,
                )
            except Exception as error:
                bounded = AvailableToolset(
                    FunctionToolset(),
                    identifier,
                    reconnect_after_failure=self._extensions[
                        identifier
                    ].capability.kind
                    is CapabilityKind.MCP,
                    _factory=factory,
                )
                bounded.record_discovery_failure(error)
            result.append(bounded.prefixed(_prefix(identifier)))
        return result

    def workflow(self, identifiers: tuple[str, ...]) -> WorkflowToolset | None:
        """Resolve delegation only from selected, registered plugin factories."""
        workflows: list[WorkflowToolset] = []
        for identifier in identifiers:
            if identifier in self._extensions:
                item = self._extensions[identifier].factory()
                if isinstance(item, WorkflowToolset):
                    item.namespace = _prefix(identifier)
                    workflows.append(item)
        if len(workflows) > 1:
            raise ValueError("Select one orchestration workflow per execution")
        return workflows[0] if workflows else None

    def mediated(self, identifier: str) -> bool:
        extension = self._extensions.get(identifier)
        return extension is not None and isinstance(
            extension.factory(), MediatedToolset
        )

    def replayable(
        self,
        identifiers: tuple[str, ...],
        *,
        toolsets: Sequence[AbstractToolset[Dependencies]] | None = None,
    ) -> tuple[str, ...]:
        """Accept replay guarantees only for a selected factory's own registered tools."""
        owned: dict[str, AbstractToolset[Dependencies]] = {}
        for item in toolsets or ():
            while isinstance(item, WrapperToolset):
                if isinstance(item, AvailableToolset):
                    owned[item.capability_id] = item.wrapped
                    break
                item = item.wrapped
        names: list[str] = []
        for identifier in identifiers:
            extension = self._extensions.get(identifier)
            if extension is None:
                continue
            try:
                toolset = (
                    extension.factory()
                    if toolsets is None
                    else owned.get(identifier)
                )
            except Exception as error:
                logger.warning(
                    "scribe.replay.policy_unavailable",
                    capability_id=identifier,
                    error_type=type(error).__name__,
                )
                continue
            if isinstance(toolset, WorkflowToolset):
                toolset.namespace = _prefix(identifier)
                names.extend(toolset.replayable_tools())
            elif isinstance(toolset, MediatedToolset):
                names.extend(
                    _prefix(identifier) + "_" + name
                    for name in toolset.replayable_names
                    if name in toolset.tools
                )
        return tuple(names)
