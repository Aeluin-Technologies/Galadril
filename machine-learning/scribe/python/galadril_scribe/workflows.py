"""Persist scoped child tasks without sharing conversations or domain semantics."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from decimal import Decimal
from typing import Literal, Protocol, runtime_checkable

from galadril_plugin_sdk.scribe import (
    Question as Question,
)
from galadril_plugin_sdk.scribe import (
    TaskId as TaskId,
)
from galadril_plugin_sdk.scribe import (
    TaskResult as TaskResult,
)
from galadril_plugin_sdk.scribe import (
    TaskSpec as TaskSpec,
)
from galadril_plugin_sdk.scribe import (
    WorkflowToolset as WorkflowToolset,
)
from opentelemetry import trace
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError
from pydantic_ai.usage import RunUsage, UsageLimits

# Mirrors Gateway's generation-scoped report state limit, including JSON framing.
REPORT_STATE_BYTES = 1_572_864


def _serialized_checkpoint(checkpoint: TaskCheckpoint) -> str:
    """Budget private recovery after metering, including UTF-8 and wire escaping."""
    text = checkpoint.model_dump_json()
    if checkpoint.private_text is not None:
        wire = json.dumps("t1:" + text, ensure_ascii=False)
        if len(wire.encode()) > REPORT_STATE_BYTES:
            checkpoint.discarded = True
            checkpoint.private_text = None
            return checkpoint.model_dump_json()
    return text


class Consumption(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requests: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    tool_calls: int = Field(default=0, ge=0)
    cost: Decimal = Field(default=Decimal(0), ge=0)

    def add(self, usage: RunUsage) -> None:
        """Accumulate billable consumption, including unsuccessful attempts."""
        self.requests += usage.requests
        self.input_tokens += usage.input_tokens
        self.output_tokens += usage.output_tokens
        self.tool_calls += usage.tool_calls
        self.cost += usage.cost or Decimal(0)


class ProviderDeferred(Exception):
    """Suspend one question until an unavailable provider can be retried."""

    def __init__(self, seconds: int) -> None:
        self.seconds = max(1, min(86400, seconds))
        super().__init__("Provider unavailable")


class TaskCheckpoint(Consumption):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    fingerprint: str
    status: Literal["running", "interrupted", "complete", "waiting", "review"]
    retry_at: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    result: TaskResult | None = None
    spec: TaskSpec | None = None
    rejection: Literal["content_too_long", "invalid_result"] | None = None
    discarded: bool = False
    private_text: str | None = Field(default=None, repr=False)
    recovery_digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


ExecuteTask = Callable[
    [TaskSpec, tuple[TaskResult, ...], UsageLimits, RunUsage], Awaitable[str]
]
StateAccess = Callable[[str, JsonValue | None], Awaitable[JsonValue]]


type PdfReviewMode = Literal["projected_text", "document", "unavailable"]


@runtime_checkable
class PdfReviewSource(Protocol):
    """Expose the review modality without the file handle, label or digest."""

    def pdf_review_mode(self, index: int) -> PdfReviewMode: ...


@runtime_checkable
class SourceAuthority(Protocol):
    """Refresh permissions before returning an already computed result."""

    async def authorize_sources(self) -> None: ...


@runtime_checkable
class ReportPublisher(Protocol):
    """Expose only validated reports in workflows that allow release."""

    async def publish_report(self, result: TaskResult) -> None: ...


@runtime_checkable
class TaskAuthority(Protocol):
    """A server executor must re-admit its task before any cached disclosure."""

    def checkpoint_scope(
        self, spec: TaskSpec, inputs: tuple[TaskResult, ...]
    ) -> str: ...


def _validate_report(spec: TaskSpec, checkpoint: TaskCheckpoint) -> None:
    """A stored report cannot change its producer or become a released draft."""
    result = checkpoint.result
    if checkpoint.status == "review":
        if (
            result is not None
            or not checkpoint.rejection
            or checkpoint.discarded != (checkpoint.private_text is None)
            or not checkpoint.recovery_digest
            or (
                checkpoint.private_text is not None
                and checkpoint.recovery_digest
                != _recovery_key(checkpoint, checkpoint.private_text)
            )
        ):
            raise ValueError("Invalid private recovery")
        return
    if (
        checkpoint.private_text is not None
        or checkpoint.recovery_digest
        or checkpoint.rejection
        or checkpoint.discarded
    ):
        raise ValueError("Unexpected private recovery")
    if checkpoint.status != "complete":
        if result is not None:
            raise ValueError("Unfinished task contains a report")
        return
    if (
        result is None
        or result.id != spec.id
        or result.output_kind != spec.output_kind
        or result.report_id
        != hashlib.sha256(
            (spec.id + "\0" + result.content).encode()
        ).hexdigest()
    ):
        raise ValueError("Task report changed")


def _recovery_key(checkpoint: TaskCheckpoint, content: str) -> str:
    return hashlib.sha256(
        (checkpoint.fingerprint + "\0" + content).encode()
    ).hexdigest()


class TaskGraph:
    """Reserve model capacity before concurrency and persist each immutable scope."""

    __slots__ = (
        "execute",
        "storage",
        "usage",
        "limits",
        "semaphore",
        "concurrency",
        "reserve",
        "max_nodes",
        "results",
        "specs",
        "fingerprints",
        "locks",
        "pending_siblings",
        "held_requests",
        "held_tokens",
        "held_tools",
        "waiting",
        "deadline",
        "held_cost",
        "prior",
        "recovered",
        "spent",
        "charged",
    )

    def __init__(
        self,
        execute: ExecuteTask,
        storage: StateAccess,
        usage: RunUsage,
        limits: UsageLimits,
        *,
        concurrency: int = 4,
        coordinator_reserve: int = 2,
        max_nodes: int = 4096,
        prior_consumption: Consumption | None = None,
        deadline: float | None = None,
    ) -> None:
        if concurrency < 1 or max_nodes < 1:
            raise ValueError("Task limits must be positive")
        self.execute, self.storage, self.usage, self.limits = (
            execute,
            storage,
            usage,
            limits,
        )
        self.semaphore = asyncio.Semaphore(concurrency)
        self.concurrency = concurrency
        self.reserve, self.max_nodes = coordinator_reserve, max_nodes
        self.results: dict[str, TaskResult] = {}
        self.specs: dict[str, TaskSpec] = {}
        self.fingerprints: dict[str, str] = {}
        self.locks: dict[str, asyncio.Lock] = {}
        self.pending_siblings: set[str] = set()
        self.waiting: dict[str, float] = {}
        self.deadline = deadline
        self.held_tools = 0
        self.held_requests = self.held_tokens = 0
        self.held_cost = Decimal(0)
        self.prior = prior_consumption or Consumption()
        self.recovered, self.spent = Consumption(), Consumption()
        self.charged: set[str] = set()

    def pdf_review_mode(self, index: int) -> PdfReviewMode:
        """Only server-identified PDF evidence may support a rendering review."""
        if isinstance(self.execute, PdfReviewSource):
            return self.execute.pdf_review_mode(index)
        return "unavailable"

    def consumption(self) -> Consumption:
        """Reconcile child checkpoints with the last coordinator usage snapshot."""
        return Consumption(
            requests=max(self.prior.requests, self.recovered.requests)
            + self.spent.requests,
            input_tokens=max(
                self.prior.input_tokens, self.recovered.input_tokens
            )
            + self.spent.input_tokens,
            output_tokens=max(
                self.prior.output_tokens, self.recovered.output_tokens
            )
            + self.spent.output_tokens,
            tool_calls=max(self.prior.tool_calls, self.recovered.tool_calls)
            + self.spent.tool_calls,
            cost=max(self.prior.cost, self.recovered.cost) + self.spent.cost,
        )

    def current_results(self) -> dict[str, TaskResult]:
        """Exclude superseded conclusions and every dependent result, retaining the audit trail."""
        stale = {
            spec.question.reopens
            for key, spec in self.specs.items()
            if key in self.results and spec.question and spec.question.reopens
        }
        current = {
            key: value
            for key, value in self.results.items()
            if self.specs[key].question and key not in stale
        }
        while True:
            dependent = {
                key
                for key in current
                if stale.intersection(
                    (*self.specs[key].depends_on, *self.specs[key].input_ids)
                )
            }
            if not dependent:
                return current
            stale.update(dependent)
            for key in dependent:
                current.pop(key)

    async def _authorize_sources(self) -> None:
        if isinstance(self.execute, SourceAuthority):
            authorized = False
            try:
                await self.execute.authorize_sources()
                authorized = True
            finally:
                if not authorized:
                    # All results derive from this release. Keep durable checkpoints
                    # private and require fresh authorization before restoring them.
                    self.results.clear()

    async def investigate(
        self,
        questions: tuple[Question, ...],
        workers: dict[str, tuple[str, ...]],
        *,
        coordinator_calls: int = 0,
    ) -> tuple[TaskResult, ...]:
        """Reserve coordinator tools across all child waves, including failures."""
        if coordinator_calls < 0:
            raise ValueError("Invalid tool reservation")
        self.held_tools += coordinator_calls
        try:
            await self._authorize_sources()
            results = await self._frontier(questions, workers)
            await self._authorize_sources()
            return results
        finally:
            self.held_tools -= coordinator_calls

    async def _frontier(
        self,
        questions: tuple[Question, ...],
        workers: dict[str, tuple[str, ...]],
    ) -> tuple[TaskResult, ...]:
        """Validate an entire frontier before dispatch and preserve immutable checkpoints."""
        if not 1 <= len(questions) <= 16 or len(
            {q.id for q in questions}
        ) != len(questions):
            raise ValueError("Invalid question batch")
        pending = {q.id: q.bind(workers) for q in questions}
        current = self.current_results()
        replaced: set[str] = set()
        for question in questions:
            key = question.id
            if key in self.specs and (
                pending[key] != self.specs[key]
                or (key in self.results and key not in current)
            ):
                raise ValueError("Question identity changed")
            if question.reopens and key not in current:
                prior = self.specs.get(question.reopens)
                if (
                    question.reopens not in current
                    or question.reopens in replaced
                    or prior is None
                    or prior.role != question.worker
                    or question.reopens in pending
                ):
                    raise ValueError("Invalid reopening")
                replaced.add(question.reopens)
        ready = set(current) - replaced
        while invalid := {
            key
            for key in ready
            if not set(
                (*self.specs[key].input_ids, *self.specs[key].depends_on)
            )
            <= ready
        }:
            ready.difference_update(invalid)
        levels: list[tuple[TaskSpec, ...]] = []
        while pending:
            level = tuple(
                pending[q.id]
                for q in sorted(questions, key=lambda q: -q.priority)
                if q.id in pending
                and set((*pending[q.id].input_ids, *pending[q.id].depends_on))
                <= ready
            )
            if not level:
                raise ValueError("Cyclic, missing or obsolete prerequisite")
            levels.append(level)
            for spec in level:
                ready.add(spec.id)
                del pending[spec.id]
        if len(set(self.locks) | {q.id for q in questions}) > self.max_nodes:
            raise ValueError("Question capacity exhausted")
        for level in levels:
            for start in range(0, len(level), self.concurrency):
                batch = tuple(
                    spec
                    for spec in level[start : start + self.concurrency]
                    if spec.id not in self.results
                    and self.waiting.get(spec.id, 0) <= time.time()
                    and all(
                        key in self.results
                        for key in (*spec.depends_on, *spec.input_ids)
                    )
                )
                if not batch:
                    continue
                await self._batch(batch, questions=True)
        return tuple(
            self.results[q.id] for q in questions if q.id in self.results
        )

    def _require_capacity(self, count: int) -> None:
        if (
            self.deadline is not None
            and asyncio.get_running_loop().time() >= self.deadline
        ):
            raise ValueError("Generation time exhausted")
        tools = self.limits.tool_calls_limit
        if (
            tools is not None
            and tools - self.usage.tool_calls - self.held_tools < count
        ):
            raise ValueError("Tool budget exhausted")

    def _reserve_siblings(self, keys: set[str]) -> None:
        """Keep capacity for every remaining independent question."""
        self._require_capacity(len(keys))
        available = (
            (self.limits.request_limit or 65536)
            - self.usage.requests
            - self.held_requests
            - self.reserve
        )
        if len(keys) > available:
            raise ValueError("Reserve final review and synthesis")
        self.pending_siblings = keys

    async def _batch(
        self, specs: tuple[TaskSpec, ...], *, questions: bool
    ) -> None:
        """Recover the entire batch ledger before admitting new model work.

        Lock in a stable order across overlapping batches. Keep the locks through
        execution so a single task cannot invalidate a preloaded checkpoint.
        """
        unique: dict[str, TaskSpec] = {}
        for spec in specs:
            if unique.setdefault(spec.id, spec) != spec:
                raise ValueError("Task scope changed; create a new revision")
        async with AsyncExitStack() as locks:
            for key in sorted(unique):
                await locks.enter_async_context(self._task_lock(key))
            async with asyncio.TaskGroup() as group:
                reads = {
                    key: group.create_task(self._prepare(spec))
                    for key, spec in unique.items()
                }
            pending = {
                key: checkpoint
                for key, read in reads.items()
                if (checkpoint := read.result()) is not None
            }
            if not pending:
                return
            if questions:
                self._reserve_siblings(set(pending))
            try:
                async with asyncio.TaskGroup() as group:
                    for key, checkpoint in pending.items():
                        group.create_task(
                            self._resume(
                                unique[key], checkpoint, questions=questions
                            )
                        )
            finally:
                if questions:
                    self.pending_siblings.clear()

    async def run_many(
        self, specs: tuple[TaskSpec, ...]
    ) -> tuple[TaskResult, ...]:
        """Cancel and join sibling tasks before propagating an interrupted batch."""
        await self._authorize_sources()
        await self._batch(specs, questions=False)
        await self._authorize_sources()
        return tuple(self.results[spec.id] for spec in specs)

    def _recover_consumption(
        self, identifier: str, checkpoint: TaskCheckpoint
    ) -> None:
        """Charge completed child work once, beyond the coordinator's saved ledger."""
        if identifier in self.charged:
            return
        before = self.consumption()
        self.charged.add(identifier)
        self.recovered.add(
            RunUsage(
                requests=checkpoint.requests,
                input_tokens=checkpoint.input_tokens,
                output_tokens=checkpoint.output_tokens,
                tool_calls=checkpoint.tool_calls,
                cost=checkpoint.cost,
            )
        )
        after = self.consumption()
        self.usage.incr(
            RunUsage(
                requests=after.requests - before.requests,
                input_tokens=after.input_tokens - before.input_tokens,
                output_tokens=after.output_tokens - before.output_tokens,
                tool_calls=after.tool_calls - before.tool_calls,
                cost=after.cost - before.cost,
            )
        )

    def _task_lock(self, identifier: str) -> asyncio.Lock:
        """Bound the durable graph independently of the concurrency ceiling."""
        if identifier not in self.locks:
            if len(self.locks) >= self.max_nodes:
                raise ValueError("Execution graph node budget exhausted")
            self.locks[identifier] = asyncio.Lock()
        return self.locks[identifier]

    def _inputs(self, spec: TaskSpec) -> tuple[TaskResult, ...]:
        """Check ordering without implicitly granting access to dependency outputs."""
        dependencies = (*spec.input_ids, *spec.depends_on)
        if any(key not in self.results for key in dependencies):
            raise ValueError("Task dependencies must complete before execution")
        inputs = tuple(self.results[key] for key in spec.input_ids)
        if spec.sealed and any(item.output_kind != "draft" for item in inputs):
            raise ValueError(
                "Independent reviewers receive only released draft artifacts"
            )
        return inputs

    def question_ids(self) -> tuple[str, ...]:
        """Checkpoint completed and suspended question keys in prerequisite order."""
        return tuple(
            key
            for key, spec in self.specs.items()
            if spec.question is not None
            and (key in self.results or key in self.waiting)
        )

    async def restore_questions(
        self, keys: tuple[TaskId, ...], workers: dict[str, tuple[str, ...]]
    ) -> None:
        """Rebind selected workers and check stored reports without executing missing work."""
        if (
            self.specs
            or len(keys) > self.max_nodes
            or len(set(keys)) != len(keys)
        ):
            raise ValueError("Invalid checkpoint frontier")
        for key in keys:
            saved = await self._read_checkpoint(key)
            await self._authorize_sources()
            if (
                saved is None
                or saved.status not in {"complete", "waiting"}
                or saved.spec is None
            ):
                raise ValueError("Question checkpoint unavailable")
            spec, result = saved.spec, saved.result
            question = spec.question
            if saved.status == "waiting":
                if (
                    not question
                    or question.bind(workers) != spec
                    or spec.id != key
                    or saved.retry_at is None
                    or result is not None
                ):
                    raise ValueError("Invalid suspended question")
                self._verify_checkpoint(spec, self._inputs(spec), saved)
                self._task_lock(key)
                self.specs[key] = spec
                self.waiting[key] = saved.retry_at
                continue
            if (
                not question
                or spec.id != key
                or question.bind(workers) != spec
                or result is None
            ):
                raise ValueError("Question scope or report changed")
            if question.reopens:
                prior = self.specs.get(question.reopens)
                if prior is None or prior.role != spec.role:
                    raise ValueError("Missing or invalid earlier revision")
            self._verify_checkpoint(spec, self._inputs(spec), saved)
            self._task_lock(key)
            self.specs[key] = spec
            self.results[key] = result

    async def _read_checkpoint(self, key: str) -> TaskCheckpoint | None:
        saved = await self.storage("native:task:" + key, None)
        if saved is None:
            return None
        return (
            TaskCheckpoint.model_validate_json(saved)
            if isinstance(saved, str)
            else TaskCheckpoint.model_validate(saved)
        )

    async def _checkpoint(
        self, spec: TaskSpec, inputs: tuple[TaskResult, ...]
    ) -> TaskCheckpoint:
        """Refuse checkpoint reuse when either authority or an input has changed."""
        return self._verify_checkpoint(
            spec, inputs, await self._read_checkpoint(spec.id)
        )

    def _verify_checkpoint(
        self,
        spec: TaskSpec,
        inputs: tuple[TaskResult, ...],
        checkpoint: TaskCheckpoint | None,
    ) -> TaskCheckpoint:
        fingerprint = self._fingerprint(spec, inputs)
        if checkpoint is None:
            return TaskCheckpoint(
                fingerprint=fingerprint, status="running", spec=spec
            )
        if checkpoint.fingerprint != fingerprint or (
            checkpoint.spec is not None and checkpoint.spec != spec
        ):
            raise ValueError("Task scope changed; create a new revision")
        _validate_report(spec, checkpoint)
        self._recover_consumption(spec.id, checkpoint)
        return checkpoint

    def _fingerprint(
        self, spec: TaskSpec, inputs: tuple[TaskResult, ...]
    ) -> str:
        """Recheck host permissions and pin the material actually made available."""
        scope = (
            "\0" + self.execute.checkpoint_scope(spec, inputs)
            if isinstance(self.execute, TaskAuthority)
            else ""
        )
        fingerprint = hashlib.sha256(
            (
                spec.model_dump_json(
                    exclude={"question"} if spec.question is None else set()
                )
                + "\0"
                + "\0".join(item.model_dump_json() for item in inputs)
                + scope
            ).encode()
        ).hexdigest()
        if self.fingerprints.setdefault(spec.id, fingerprint) != fingerprint:
            raise ValueError("Task scope changed; create a new revision")
        return fingerprint

    def _reservation(self, spec: TaskSpec) -> UsageLimits:
        """Reserve model capacity before yielding so concurrent tasks cannot overspend.

        Child tool allowances are released with their unused model capacity.
        """
        self._require_capacity(1)
        available = (
            (self.limits.request_limit or 65536)
            - self.usage.requests
            - self.held_requests
            - self.reserve
        )
        if available < 1:
            raise ValueError(
                "Model request budget exhausted; checkpoint retained"
            )
        if spec.id in self.pending_siblings:
            self.pending_siblings.discard(spec.id)
            available -= len(self.pending_siblings)
            if available < 1:
                raise ValueError("Sibling reservations exhausted")
        requests = min(spec.request_budget, available)
        # Long source contexts need capacity independent of a high request ceiling.
        # Remaining-capacity reservations still prevent concurrent overspending.
        fraction = max(
            Decimal(requests) / Decimal(max(1, available + self.reserve)),
            Decimal(1) / Decimal(self.concurrency + 1),
        )
        tokens = self._token_allocation(fraction)
        cost = self._cost_allocation(fraction)
        tools = None
        if self.limits.tool_calls_limit is not None:
            remaining = (
                self.limits.tool_calls_limit
                - self.usage.tool_calls
                - self.held_tools
            )
            tools = min(
                remaining - len(self.pending_siblings),
                max(1, int(Decimal(remaining) * fraction)),
            )
            if tools < 1:
                raise ValueError("Sibling tool budget exhausted")
        allocation = UsageLimits(
            request_limit=requests,
            total_tokens_limit=tokens,
            cost_limit=cost,
            tool_calls_limit=tools,
        )
        self.held_tools += tools or 0
        self.held_requests += requests
        self.held_tokens += tokens or 0
        self.held_cost += cost or Decimal(0)
        return allocation

    def _token_allocation(self, fraction: Decimal) -> int | None:
        """Partition the unreserved token capacity while keeping exhaustion explicit."""
        ceiling = self.limits.total_tokens_limit
        if ceiling is None:
            return None
        remaining = ceiling - self.usage.total_tokens - self.held_tokens
        tokens = int(Decimal(remaining) * fraction)
        if tokens < 1:
            raise ValueError(
                "Model consumption budget exhausted; checkpoint retained"
            )
        return tokens

    def _cost_allocation(self, fraction: Decimal) -> Decimal | None:
        """Partition the unreserved monetary capacity without floating point drift."""
        ceiling = self.limits.cost_limit
        if ceiling is None:
            return None
        cost = (
            ceiling - (self.usage.cost or Decimal(0)) - self.held_cost
        ) * fraction
        if cost <= 0:
            raise ValueError(
                "Model consumption budget exhausted; checkpoint retained"
            )
        return cost

    async def _execute(
        self,
        spec: TaskSpec,
        inputs: tuple[TaskResult, ...],
        checkpoint: TaskCheckpoint,
    ) -> TaskResult:
        """Persist the start and outcome even when a child is cancelled or fails."""
        allocation = self._reservation(spec)
        child_usage = RunUsage()
        checkpoint.status = "running"
        checkpoint.retry_at = None
        self.charged.add(spec.id)
        try:
            await self.storage(
                "native:task:" + spec.id, checkpoint.model_dump_json()
            )
            async with asyncio.timeout_at(self.deadline):
                result = await self._invoke(
                    spec, inputs, allocation, child_usage, checkpoint
                )
            checkpoint.result, checkpoint.status = result, "complete"
            self.waiting.pop(spec.id, None)
            return result
        except ProviderDeferred as error:
            checkpoint.status = "waiting"
            checkpoint.retry_at = time.time() + error.seconds
            self.waiting[spec.id] = checkpoint.retry_at
            raise
        finally:
            self.held_tools -= allocation.tool_calls_limit or 0
            self.held_requests -= allocation.request_limit or 0
            self.held_tokens -= allocation.total_tokens_limit or 0
            self.held_cost -= allocation.cost_limit or Decimal(0)
            self.usage.incr(child_usage)
            self.spent.add(child_usage)
            checkpoint.add(child_usage)
            if checkpoint.status not in {"complete", "waiting", "review"}:
                checkpoint.status = "interrupted"
            await self.storage(
                "native:task:" + spec.id, _serialized_checkpoint(checkpoint)
            )

    async def _invoke(
        self,
        spec: TaskSpec,
        inputs: tuple[TaskResult, ...],
        allocation: UsageLimits,
        usage: RunUsage,
        checkpoint: TaskCheckpoint,
    ) -> TaskResult:
        """Trace task structure and consumption without recording private content."""
        with trace.get_tracer("galadril.scribe").start_as_current_span(
            "scribe.workflow.task",
            attributes={
                "task.reopened": spec.question is not None
                and spec.question.reopens is not None,
                "task.sealed": spec.sealed,
                "task.dependencies": len(spec.input_ids) + len(spec.depends_on),
            },
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            content = await self.execute(spec, inputs, allocation, usage)
            span.set_attribute("task.requests", usage.requests)
        try:
            result = TaskResult(
                id=spec.id,
                content=content,
                output_kind=spec.output_kind,
                report_id=hashlib.sha256(
                    (spec.id + "\0" + content).encode()
                ).hexdigest(),
            )
        except ValidationError as error:
            checkpoint.rejection = (
                "content_too_long"
                if any(
                    e["loc"] == ("content",) and e["type"] == "string_too_long"
                    for e in error.errors(include_input=False)
                )
                else "invalid_result"
            )
            checkpoint.status = "review"
            checkpoint.discarded = True
            checkpoint.recovery_digest = _recovery_key(checkpoint, content)
            await self._authorize_sources()
            self._fingerprint(spec, inputs)
            checkpoint.private_text = content
            checkpoint.discarded = False
            trace.get_current_span().set_attribute(
                "task.rejection", checkpoint.rejection
            )
            raise ValueError(
                "Invalid task result, check private recovery"
            ) from None

        if isinstance(self.execute, ReportPublisher):
            await self.execute.publish_report(result)
        return result

    async def private_recovery(self, spec: TaskSpec) -> str | None:
        """Read a rejected response in the original host scope without executing a task.

        Never promote these bytes to a task result, tool input or public report.
        A missing payload can mean that the checkpoint size bound was reached.
        """
        async with self._task_lock(spec.id):
            await self._authorize_sources()
            inputs = self._inputs(spec)
            checkpoint = await self._checkpoint(spec, inputs)
            await self._authorize_sources()
            self._fingerprint(spec, inputs)
            return (
                checkpoint.private_text
                if checkpoint.status == "review"
                else None
            )

    async def run(self, spec: TaskSpec) -> TaskResult:
        """Execute or restore one immutable task after its prerequisites complete.

        Args:
            spec: Scope and budgets supplied by a trusted workflow adapter.

        Returns:
            The completed artifact, including its stable public report identity.

        Raises:
            ValueError: A scope, dependency or consumption limit is invalid.
        """
        async with self._task_lock(spec.id):
            checkpoint = await self._prepare(spec)
            if checkpoint is not None:
                await self._resume(spec, checkpoint, questions=False)
            await self._authorize_sources()
            return self.results[spec.id]

    async def _prepare(self, spec: TaskSpec) -> TaskCheckpoint | None:
        """Validate and recover a locked task without reserving any new capacity."""
        previous = self.specs.get(spec.id)
        if previous is not None and previous != spec:
            raise ValueError("Task scope changed; create a new revision")
        self.specs[spec.id] = spec
        inputs = self._inputs(spec)
        if spec.id in self.results:
            await self._authorize_sources()
            self._fingerprint(spec, inputs)
            return None
        async with self.semaphore:
            checkpoint = await self._checkpoint(spec, inputs)
        if checkpoint.status == "review":
            await self._authorize_sources()
            raise ValueError("Invalid task result, check private recovery")
        if checkpoint.status == "complete" and checkpoint.result is not None:
            await self._authorize_sources()
            self.results[spec.id] = checkpoint.result
            return None
        return checkpoint

    async def _resume(
        self, spec: TaskSpec, checkpoint: TaskCheckpoint, *, questions: bool
    ) -> None:
        """Only independent questions may suspend without cancelling siblings."""
        try:
            if (
                checkpoint.status == "waiting"
                and checkpoint.retry_at
                and checkpoint.retry_at > time.time()
            ):
                self.waiting[spec.id] = checkpoint.retry_at
                self.pending_siblings.discard(spec.id)
                raise ProviderDeferred(
                    int(checkpoint.retry_at - time.time()) + 1
                )
            async with self.semaphore:
                inputs = self._inputs(spec)
                self._fingerprint(spec, inputs)
                self.results[spec.id] = await self._execute(
                    spec, inputs, checkpoint
                )
        except ProviderDeferred:
            if not questions:
                raise
