"""Optional Scribe contracts for registered, host-mediated Python toolsets."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Annotated, Literal, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from pydantic_ai import RunContext
from pydantic_ai.messages import ModelResponse
from pydantic_ai.models import Model
from pydantic_ai.toolsets import AbstractToolset, FunctionToolset

ReasoningEffort = Literal[
    "none", "minimal", "low", "medium", "high", "xhigh", "max"
]


class TokenWindow(BaseModel):
    """Provider limits for combined context and generated tokens per response."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    context: int = Field(ge=1024, le=2**31 - 1)
    output: int = Field(ge=512, le=2**31 - 1)

    @model_validator(mode="after")
    def consistent(self) -> TokenWindow:
        """Require space for both the request and a generated response."""
        if self.output >= self.context:
            raise ValueError("Output must leave space for input")
        return self


class ModelConfig(BaseModel):
    """Describe a deployed provider independently of an individual request."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    provider: Literal["openai", "vllm", "registry"] = "vllm"
    model: str = Field(min_length=1, max_length=256)
    base_url: str | None = None
    api_key: SecretStr | None = Field(default=None, min_length=1)
    reasoning_efforts: tuple[ReasoningEffort, ...] = ()
    default_reasoning_effort: ReasoningEffort | None = None
    reserve_structured_output: bool = Field(default=False, strict=True)
    structured_window: TokenWindow | None = None

    @model_validator(mode="after")
    def provider_configuration(self) -> ModelConfig:
        """Keep official credentials off compatible servers and fail closed on effort."""
        from urllib.parse import urlsplit

        if self.provider == "registry":
            if (
                self.model != "scribe.generation"
                or self.api_key is not None
                or self.base_url is not None
                or self.reasoning_efforts
                or self.structured_window
            ):
                raise ValueError(
                    "Registry generation requires only the logical slot"
                )
        elif self.provider == "openai":
            if self.base_url is not None:
                raise ValueError(
                    "Official OpenAI does not accept a custom endpoint"
                )
        elif self.base_url is None:
            raise ValueError("vLLM requires an explicit endpoint")
        else:
            url = urlsplit(self.base_url)
            if (
                url.scheme not in {"http", "https"}
                or not url.hostname
                or url.username is not None
                or url.password is not None
                or url.query
                or url.fragment
            ):
                raise ValueError("Invalid vLLM endpoint")
        if self.reserve_structured_output and (
            self.provider != "openai"
            or not {"medium", "low"}.issubset(self.reasoning_efforts)
        ):
            raise ValueError(
                "Structured output reservation requires medium and low reasoning"
            )
        if len(set(self.reasoning_efforts)) != len(self.reasoning_efforts):
            raise ValueError("Reasoning efforts must be unique")
        if (
            self.default_reasoning_effort is not None
            and self.default_reasoning_effort not in self.reasoning_efforts
        ):
            raise ValueError("Default reasoning effort is not supported")
        return self


def _validate_model_contract(model: object, config: object) -> None:
    if not isinstance(model, Model) or not isinstance(config, ModelConfig):
        raise ValueError("Plugin model must use native Scribe contracts")


@dataclass(frozen=True, slots=True)
class RegisteredModel:
    """Keeps provider settings in deployment code rather than run parameters."""

    model: Model
    config: ModelConfig

    def __post_init__(self) -> None:
        _validate_model_contract(self.model, self.config)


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
    request_budget: int = Field(default=16, ge=1, le=256)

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
    content: str = Field(max_length=196608)
    output_kind: Literal["internal", "draft"] = "internal"
    report_id: str = Field(default="", max_length=64)


class TaskGraph(Protocol):
    """Submit scoped work to the host without controlling scheduling or storage."""

    @property
    def results(self) -> Mapping[str, TaskResult]: ...

    @property
    def waiting(self) -> Mapping[str, float]: ...

    async def run(self, spec: TaskSpec) -> TaskResult: ...

    async def run_many(
        self, specs: tuple[TaskSpec, ...]
    ) -> tuple[TaskResult, ...]: ...

    async def investigate(
        self,
        questions: tuple[Question, ...],
        workers: dict[str, tuple[str, ...]],
        *,
        coordinator_calls: int = 0,
    ) -> tuple[TaskResult, ...]: ...


class Dependencies(Protocol):
    """Run-scoped host services. Never include delegation in tool arguments."""

    client: httpx.AsyncClient
    tools_url: str
    capability: str
    progress: Callable[[str], Awaitable[None]] | None
    provider_delay: int | None

    @property
    def tasks(self) -> TaskGraph | None: ...


class MediatedToolset(FunctionToolset[Dependencies]):
    """Registered adapters exchange authority through Gateway before MCP calls."""

    replayable_names: tuple[str, ...] = ()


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

    # Explicit opt-in for plugin-authored tasks, separate from dynamic workers.
    library_tasks: frozenset[str] = frozenset()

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
