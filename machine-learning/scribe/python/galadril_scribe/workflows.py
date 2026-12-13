"""Persist scoped child tasks without sharing conversations or domain semantics."""

from __future__ import annotations

import asyncio
import hashlib
import time
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Annotated, Literal

from opentelemetry import trace
from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator
from pydantic_ai import RunContext
from pydantic_ai.messages import ModelResponse
from pydantic_ai.toolsets import AbstractToolset, FunctionToolset
from pydantic_ai.usage import RunUsage, UsageLimits

from galadril_scribe.dependencies import Dependencies

TaskId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]


class Question(BaseModel):
    """A coordinator can schedule work but cannot choose credentials or arbitrary skills."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        hide_input_in_errors=True,
        str_strip_whitespace=True,
    )
    id: TaskId
    worker: TaskId
    objective: str = Field(min_length=1, max_length=1500)
    criterion: str = Field(min_length=1, max_length=512)
    priority: int = Field(default=1, ge=0, le=9)
    parent: TaskId | None = None
    reopens: TaskId | None = None
    depends_on: tuple[TaskId, ...] = Field(default=(), max_length=16)
    input_ids: tuple[TaskId, ...] = Field(default=(), max_length=4)
    request_budget: int = Field(default=3, ge=1, le=12)

    def bind(self, workers: dict[str, tuple[str, ...]]) -> TaskSpec:
        """Resolve roles against this installed workflow. Ordering never releases content."""
        skills = workers.get(self.worker)
        if not skills or self.reopens == self.id or self.parent == self.id:
            raise ValueError("Invalid delegation")
        preceding = tuple(
            dict.fromkeys(
                (*self.depends_on, *((self.parent,) if self.parent else ()))
            )
        )
        return TaskSpec(
            id=self.id,
            role=self.worker,
            skill_ids=skills,
            depends_on=preceding,
            input_ids=self.input_ids,
            request_budget=self.request_budget,
            question=self,
            prompt=self.objective
            + "\nCompletion criterion: "
            + self.criterion
            + "\nReturn only a concise finding, supporting source references, contrary evidence and remaining gaps. Never provide private reasoning or a conversation transcript.",
        )


class TaskSpec(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True
    )
    id: TaskId
    skill_ids: tuple[str, ...] = Field(min_length=1, max_length=8)
    prompt: str = Field(default="", max_length=65536)
    evidence: tuple[int, ...] = Field(default=(), max_length=8)
    input_ids: tuple[TaskId, ...] = Field(default=(), max_length=512)
    depends_on: tuple[TaskId, ...] = Field(default=(), max_length=512)
    sealed: bool = False
    output_kind: Literal["internal", "draft"] = "internal"
    request_budget: int = Field(default=16, ge=1, le=256)
    role: TaskId = "research"
    question: Question | None = None

    @model_validator(mode="after")
    def scoped(self) -> TaskSpec:
        """Keep scheduling dependencies separate from permission to read artifacts."""
        if self.sealed and (
            self.prompt or not self.input_ids or self.output_kind != "internal"
        ):
            raise ValueError("Sealed tasks accept only released draft inputs")
        for values in (
            self.skill_ids,
            self.evidence,
            self.input_ids,
            self.depends_on,
        ):
            if len(set(values)) != len(values):
                raise ValueError("Task scopes must be unique")
        if self.id in (*self.input_ids, *self.depends_on) or any(
            index < 0 for index in self.evidence
        ):
            raise ValueError("Invalid task dependency or evidence index")
        return self


class TaskResult(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True
    )
    id: TaskId
    content: str = Field(max_length=65536)
    output_kind: Literal["internal", "draft"] = "internal"
    report_id: str = Field(default="", max_length=64)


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
    status: Literal["running", "interrupted", "complete", "waiting"]
    retry_at: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    result: TaskResult | None = None
    spec: TaskSpec | None = None


ExecuteTask = Callable[
    [TaskSpec, tuple[TaskResult, ...], UsageLimits, RunUsage], Awaitable[str]
]
StateAccess = Callable[[str, JsonValue | None], Awaitable[JsonValue]]


def _pending_calls(ctx: RunContext[Dependencies]) -> int:
    """Reserve this sequential call and subsequent tools until the framework bills them."""
    for message in reversed(ctx.messages):
        if isinstance(message, ModelResponse):
            calls = message.tool_calls
            for index, call in enumerate(calls):
                if call.tool_call_id == ctx.tool_call_id:
                    return len(calls) - index
            return max(1, len(calls))
    return 1


class WorkflowToolset(FunctionToolset[Dependencies]):
    """Trusted plugin policy and scoped tools for a registered workflow.

    Workflow instructions apply to the coordinator and child missions.
    PydanticAI owns the toolset's native instruction registration.
    """

    def __init__(
        self,
        *,
        instructions: str,
        skill_ids: tuple[str, ...],
        research_factory: Callable[[], AbstractToolset[Dependencies]],
        replayable_names: tuple[str, ...] = (),
        role_instructions: dict[str, str] | None = None,
        workers: dict[str, tuple[str, ...]] | None = None,
        library_workers: tuple[str, ...] = (),
        research_workers: tuple[str, ...] = (),
    ) -> None:
        super().__init__()
        self.workflow_instructions = instructions
        self.skill_ids = skill_ids
        self.research_factory = research_factory
        self.namespace = ""
        self.replayable_names = replayable_names
        self.role_instructions = role_instructions or {}
        self.workers = dict(workers or {})
        self.library_workers = frozenset(library_workers)
        self.research_workers = frozenset(research_workers)
        if not self.library_workers.union(
            self.research_workers
        ) <= self.workers.keys() or any(
            not skills or not set(skills) <= set(skill_ids)
            for skills in self.workers.values()
        ):
            raise ValueError("Unregistered workflow scope")
        if self.workers:
            self.workflow_instructions += (
                "\nWork iteratively on your own by default. Delegate only independent searches, specialist questions or adversarial verification. Never delegate a routine lookup. Available roles: "
                + ", ".join(sorted(self.workers))
                + ". Group independent work in one call. Check contrary sources and unresolved criteria before synthesis. Reopen a conclusion under a fresh id when new evidence challenges it. Do not duplicate resolved work."
            )

            @self.tool(sequential=True)
            async def investigate_questions(
                ctx: RunContext[Dependencies],
                questions: tuple[Question, ...],
                purpose: Literal["independent", "specialist", "adversarial"],
            ) -> list[dict[str, str]]:
                """Investigate a frontier in dependency order. Only input_ids share specific previous findings. Parent and depends_on order work only. Give a fresh id and reopens for contradictions."""
                if purpose == "independent" and len(questions) < 2:
                    return [{"status": "perform the single lookup directly"}]
                if ctx.deps.tasks is None:
                    return [{"status": "delegation unavailable"}]
                try:
                    answers = await ctx.deps.tasks.investigate(
                        questions,
                        self.workers,
                        coordinator_calls=_pending_calls(ctx),
                    )
                except ValueError:
                    return [
                        {
                            "status": "unavailable or budget reserved for synthesis"
                        }
                    ]
                return [
                    {
                        "id": row.id,
                        "report": row.report_id,
                        "finding": row.content[:2048],
                        "complete_excerpt": str(len(row.content) <= 2048),
                    }
                    for row in answers
                ] + [
                    {
                        "id": question.id,
                        "status": "waiting_for_provider"
                        if question.id in ctx.deps.tasks.waiting
                        else "waiting_for_dependency",
                    }
                    for question in questions
                    if question.id not in ctx.deps.tasks.results
                ]

    def replayable_tools(self) -> tuple[str, ...]:
        """Expose only replay guarantees declared by installed plugin code."""
        return tuple(
            self.namespace + "_" + name
            for name in self.replayable_names
            if name in self.tools
        )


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
            return await self._frontier(questions, workers)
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
                self._require_capacity(len(batch))
                available = (
                    (self.limits.request_limit or 65536)
                    - self.usage.requests
                    - self.held_requests
                    - self.reserve
                )
                if (
                    sum(1 for spec in batch if spec.id not in self.results)
                    > available
                ):
                    raise ValueError("Reserve final review and synthesis")
                self.pending_siblings = {
                    spec.id for spec in batch if spec.id not in self.results
                }
                try:
                    async with asyncio.TaskGroup() as group:
                        for spec in batch:
                            group.create_task(self._answer(spec))
                finally:
                    self.pending_siblings.clear()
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

    async def _answer(self, spec: TaskSpec) -> None:
        """A missing provider suspends a branch without cancelling independent work."""
        try:
            await self.run(spec)
        except ProviderDeferred:
            return

    async def run_many(
        self, specs: tuple[TaskSpec, ...]
    ) -> tuple[TaskResult, ...]:
        """Cancel and join sibling tasks before propagating an interrupted batch."""
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(self.run(spec)) for spec in specs]
        return tuple(task.result() for task in tasks)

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
                or result.id != key
                or result.output_kind != spec.output_kind
                or result.report_id
                != hashlib.sha256(
                    (key + "\0" + result.content).encode()
                ).hexdigest()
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
        fingerprint = hashlib.sha256(
            (
                spec.model_dump_json(
                    exclude={"question"} if spec.question is None else set()
                )
                + "\0"
                + "\0".join(item.model_dump_json() for item in inputs)
            ).encode()
        ).hexdigest()
        if checkpoint is None:
            return TaskCheckpoint(
                fingerprint=fingerprint, status="running", spec=spec
            )
        if checkpoint.fingerprint != fingerprint:
            raise ValueError("Task scope changed; create a new revision")
        self._recover_consumption(spec.id, checkpoint)
        return checkpoint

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
                    spec, inputs, allocation, child_usage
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
            if checkpoint.status not in {"complete", "waiting"}:
                checkpoint.status = "interrupted"
            await self.storage(
                "native:task:" + spec.id, checkpoint.model_dump_json()
            )

    async def _invoke(
        self,
        spec: TaskSpec,
        inputs: tuple[TaskResult, ...],
        allocation: UsageLimits,
        usage: RunUsage,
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
        return TaskResult(
            id=spec.id,
            content=content,
            output_kind=spec.output_kind,
            report_id=hashlib.sha256(
                (spec.id + "\0" + content).encode()
            ).hexdigest(),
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
            previous = self.specs.get(spec.id)
            if previous is not None and previous != spec:
                raise ValueError("Task scope changed; create a new revision")
            self.specs[spec.id] = spec
            if spec.id in self.results:
                return self.results[spec.id]
            inputs = self._inputs(spec)
            checkpoint = await self._checkpoint(spec, inputs)
            if (
                checkpoint.status == "waiting"
                and checkpoint.retry_at
                and checkpoint.retry_at > time.time()
            ):
                self.waiting[spec.id] = checkpoint.retry_at
                raise ProviderDeferred(
                    int(checkpoint.retry_at - time.time()) + 1
                )
            if (
                checkpoint.status == "complete"
                and checkpoint.result is not None
            ):
                self.results[spec.id] = checkpoint.result
                return checkpoint.result
            async with self.semaphore:
                result = await self._execute(spec, inputs, checkpoint)
            self.results[spec.id] = result
            return result
