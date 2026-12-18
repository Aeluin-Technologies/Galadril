"""Versioned, inert experiment declarations and the numerical simulator port."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from operator import not_
from random import Random
from typing import Annotated, Literal, Protocol, Self

from pydantic import (
    Field,
    JsonValue,
    StrictBool,
    StrictInt,
    model_validator,
)

from amarth.intervention import Change as Change
from amarth.intervention import Condition as Condition
from amarth.intervention import Contract as Contract
from amarth.intervention import Digest as Digest
from amarth.intervention import Key as Key
from amarth.intervention import Name as Name
from amarth.intervention import Ports as Ports
from amarth.intervention import Scalar as Scalar
from amarth.intervention import Tick as Tick
from amarth.intervention import Variable as Variable
from amarth.optimization_contract import Opportunity, Problem, Search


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
    optimization: Problem | None = Field(default=None, exclude_if=not_)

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
        if self.optimization:
            self.optimization.bind(self.observe, self.horizon, self.levels)
            for column in (0, -1):
                bounds = tuple(
                    d.assignment(
                        min(d.values) if column == 0 else max(d.values)
                    )
                    for d in self.optimization.decisions
                )
                self._validate_changes(
                    variables, Variant(name="decision", changes=bounds)
                )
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
    optimization: Search | None = Field(default=None, exclude_if=not_)
    proposal: Problem | None = Field(default=None, exclude_if=not_)
    opportunities: tuple[Opportunity, ...] = Field(
        default=(), max_length=32, exclude_if=not_
    )
    reused: tuple[Name, ...] = Field(default=(), exclude_if=not_)
