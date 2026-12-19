"""Versioned, inert experiment declarations and the numerical simulator port."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from operator import not_
from random import Random
from typing import Annotated, Literal, Protocol, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StrictBool,
    StrictFloat,
    StrictInt,
    model_validator,
)

type Name = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,62}$")]
type Key = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
type Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
type Tick = Annotated[StrictInt, Field(ge=1, le=96)]
type Scalar = Annotated[StrictFloat, Field(ge=-(2**53 - 1), le=2**53 - 1)]
type Ports = Annotated[dict[Name, Name], Field(min_length=1, max_length=32)]


class Contract(BaseModel):
    """Reject extra fields, coercions of quantities and unbounded identifiers."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        allow_inf_nan=False,
        hide_input_in_errors=True,
    )


class Variable(Contract):
    """Initialize from a constant, observed feature, or scoped partition metric."""

    name: Name
    field: (
        Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")] | None
    ) = None
    metric: (
        Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.]{0,255}$")] | None
    ) = None
    value: Scalar | None = None
    mutable: StrictBool = False
    min: Scalar | None = None
    max: Scalar | None = None
    spread: Scalar = Field(default=0, ge=0)

    @model_validator(mode="after")
    def check_origin(self) -> Self:
        """A writable control always has a finite intervention domain."""
        if (
            sum(x is not None for x in (self.field, self.metric, self.value))
            != 1
        ):
            raise ValueError("Ambiguous variable origin")
        if self.mutable or self.min is not None or self.max is not None:
            if self.min is None or self.max is None or self.min > self.max:
                raise ValueError("Invalid variable limits")
            if (
                self.value is not None
                and not self.min <= self.value <= self.max
            ):
                raise ValueError("Invalid initial value")
        return self


class Condition(Contract):
    """Compare a state variable to an explicit numerical threshold."""

    variable: Name
    op: Literal["le", "ge"]
    threshold: Scalar

    def holds(self, state: Mapping[str, float]) -> bool:
        """Evaluate against a single immutable observation of state."""
        value = state[self.variable]
        return (
            value <= self.threshold
            if self.op == "le"
            else value >= self.threshold
        )


class Change(Contract):
    """Hold a control within an inclusive time window, optionally in one partition."""

    variable: Name
    value: Scalar
    at: Tick = 1
    until: Tick | None = None
    when: Condition | None = None
    node: Key | None = None


class Variant(Contract):
    """A named sequence of simultaneous or scheduled interventions."""

    name: Name
    changes: Annotated[tuple[Change, ...], Field(min_length=1, max_length=16)]


class Request(Contract):
    """Only alternate interventions may be supplied by a replay request."""

    variants: Annotated[tuple[Variant, ...], Field(min_length=1, max_length=8)]

    @model_validator(mode="after")
    def unique(self) -> Self:
        """Keep the original arm unambiguous in every comparison."""
        names = {v.name for v in self.variants}
        if len(names) != len(self.variants) or "reference" in names:
            raise ValueError("Invalid variant identity")
        return self


class Link(Contract):
    """Transfer a weighted result to another scope at the next tick."""

    source: Key
    target: Key
    variable: Name
    into: Name
    weight: Scalar


class Stage(Contract):
    """Wire named state variables to the local ports of one trusted simulator."""

    id: Name
    method: Name
    version: Annotated[str, Field(min_length=1, max_length=64)]
    inputs: Ports
    outputs: Ports
    options: Annotated[dict[Name, JsonValue], Field(max_length=32)] = Field(
        default_factory=dict
    )


class Plan(Request):
    """A published program with explicit scheduling and scientific work limits."""

    version: Annotated[StrictInt, Field(ge=1, le=1)]
    seed: Annotated[StrictInt, Field(ge=0, le=2147483647)] = 0
    horizon: Tick = 1
    replications: Annotated[StrictInt, Field(ge=1, le=1024)] = 1
    workers: Annotated[StrictInt, Field(ge=1, le=8)] = 1
    budget: Annotated[StrictInt, Field(ge=1, le=262144)] = 8192
    variables: Annotated[
        tuple[Variable, ...], Field(min_length=1, max_length=32)
    ]
    stages: Annotated[tuple[Stage, ...], Field(min_length=1, max_length=12)]
    observe: Annotated[tuple[Name, ...], Field(min_length=1, max_length=8)]
    levels: Annotated[
        tuple[Annotated[StrictInt, Field(ge=0, le=12)], ...],
        Field(min_length=1, max_length=13),
    ] = (0,)
    links: Annotated[tuple[Link, ...], Field(max_length=32)] = ()
    target: Condition | None = None

    @model_validator(mode="after")
    def validate_program(self) -> Self:
        """Reject dangling bindings and ambiguous interventions before executing."""
        variables = {v.name: v for v in self.variables}
        if len(variables) != len(self.variables) or len(
            {s.id for s in self.stages}
        ) != len(self.stages):
            raise ValueError("Duplicate program binding")
        if (
            len(set(self.levels)) != len(self.levels)
            or len(set(self.observe)) != len(self.observe)
            or not set(self.observe) <= variables.keys()
        ):
            raise ValueError("Invalid observation")
        if self.target and self.target.variable not in self.observe:
            raise ValueError("Unobserved target")
        for stage in self.stages:
            if not set(
                (*stage.inputs.values(), *stage.outputs.values())
            ) <= variables.keys() or len(set(stage.outputs.values())) != len(
                stage.outputs
            ):
                raise ValueError("Invalid stage wiring")
        for link in self.links:
            if (
                link.variable not in variables
                or link.into not in variables
                or link.source == link.target
            ):
                raise ValueError("Invalid exchange")
        for variant in self.variants:
            self._validate_changes(variables, variant)
        return self

    def _validate_changes(
        self, variables: Mapping[str, Variable], variant: Variant
    ) -> None:
        for index, change in enumerate(variant.changes):
            var = variables.get(change.variable)
            if (
                not var
                or not var.mutable
                or var.min is None
                or var.max is None
                or not var.min <= change.value <= var.max
            ):
                raise ValueError("Unauthorized intervention")
            stop = change.until or self.horizon
            if not change.at <= stop <= self.horizon or (
                change.when and change.when.variable not in variables
            ):
                raise ValueError("Invalid intervention schedule")
            for prev in variant.changes[:index]:
                same = prev.variable == change.variable and (
                    not prev.node or not change.node or prev.node == change.node
                )
                if (
                    same
                    and prev.at <= stop
                    and change.at <= (prev.until or self.horizon)
                ):
                    raise ValueError("Conflicting interventions")

    def replay(self, request: Request) -> Self:
        """Bind new arms under the original immutable variable and method limits."""
        return type(self).model_validate(
            {**self.model_dump(), **request.model_dump()}
        )


class Method(Contract):
    """Describe scientific meaning and computational cost per stage call."""

    name: Name
    version: str
    capabilities: tuple[str, ...]
    assumptions: tuple[str, ...]
    requirements: tuple[str, ...]
    modifiable: tuple[str, ...]
    execution: str
    semantics: Literal[
        "simulated",
        "conditional_forecast",
        "counterfactual",
        "causal_intervention",
    ]
    uncertainty: tuple[str, ...]
    stochastic: StrictBool
    work: Annotated[StrictInt, Field(ge=1, le=262144)] = 1


@dataclass(frozen=True, slots=True)
class Data:
    """Read-only numerical evidence. No credentials, IO ports or invocation handles."""

    columns: Mapping[str, tuple[float, ...]]
    values: Mapping[str, float]
    horizon: int
    curves: Mapping[str, tuple[float, ...]] = field(
        default_factory=dict[str, tuple[float, ...]]
    )
    node: str = ""


@dataclass(frozen=True, slots=True)
class Scope:
    """An independently measured point in the authorized partition tree."""

    node: str
    depth: int
    data: Data


class Kernel(Protocol):
    """A fitted, thread-safe state transition using only its supplied draws."""

    def advance(
        self,
        inputs: Mapping[str, float],
        previous: Mapping[str, float],
        tick: int,
        rng: Random,
    ) -> Mapping[str, float]: ...


class Simulator(Protocol):
    """Scientific adapter supplied by trusted composition, never by a manifest."""

    @property
    def contract(self) -> Method: ...
    def prepare(self, stage: Stage, data: Data) -> Kernel: ...


type Cell = str | int | float
type Table = list[dict[str, Cell]]


class Result(Contract):
    """Immutable publication envelope for downstream analytical consumers."""

    version: Literal[1] = 1
    reference: Digest
    plan: Plan
    methods: tuple[Method, ...]
    tables: dict[str, Table]
    reused: tuple[Name, ...] = Field(default=(), exclude_if=not_)
