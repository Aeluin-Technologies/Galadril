"""Versioned finite policy spaces, solver port and signed search evidence."""

from dataclasses import dataclass
from fractions import Fraction
from math import prod
from typing import Annotated, Literal, Protocol, Self

from pydantic import Field, StrictBool, StrictInt, model_validator

from amarth.intervention import (
    Change,
    Condition,
    Contract,
    Digest,
    Key,
    Name,
    Scalar,
    Tick,
)

type Level = Annotated[StrictInt, Field(ge=0, le=12)]
type Ordinal = Annotated[StrictInt, Field(ge=0, lt=1_000_000_000)]
type Version = Annotated[str, Field(min_length=1, max_length=64)]
type Nonnegative = Annotated[Scalar, Field(ge=0)]
type Count = Annotated[StrictInt, Field(ge=0, le=64)]
type Direction = Literal["min", "max"]
type Status = Literal[
    "optimal", "infeasible", "approximate", "indeterminate", "pareto"
]


class Decision(Contract):
    """One finite choice applied to a subject, window and previous-state condition."""

    name: Name
    variable: Name
    values: Annotated[tuple[Scalar, ...], Field(min_length=1, max_length=64)]
    costs: Annotated[tuple[Nonnegative, ...], Field(max_length=64)] = ()
    at: Tick = 1
    until: Tick | None = None
    when: Condition | None = None
    node: Key | None = None

    @model_validator(mode="after")
    def aligned(self) -> Self:
        """Charge one commitment cost per choice, even for conditional policies."""
        if len(set(self.values)) != len(self.values) or (
            self.costs and len(self.costs) != len(self.values)
        ):
            raise ValueError("Invalid decision domain")
        return self

    def assignment(self, value: float) -> Change:
        """Map one solver-independent value to the original intervention vocabulary."""
        return Change(
            variable=self.variable,
            value=value,
            at=self.at,
            until=self.until,
            node=self.node,
            when=self.when,
        )


class Threshold(Contract):
    """A comparison on one replica or a statistic."""

    op: Literal["le", "ge"]
    threshold: Scalar

    def accepts_cost(self, value: Fraction) -> bool:
        """Compare sums in canonical decimal units before any display rounding."""
        bound = Fraction(str(self.threshold))
        return value <= bound if self.op == "le" else value >= bound

    def accepts(self, value: float) -> bool:
        """Include equality in both directions."""
        return (
            value <= self.threshold
            if self.op == "le"
            else value >= self.threshold
        )


class Measure(Contract):
    """Aggregate across contexts first and across independent replications second."""

    metric: Name
    node: Key | None = None
    level: Level | None = None
    tick: Tick | None = None
    aggregate: Literal["mean", "min", "max"] = "mean"
    statistic: Literal["mean", "min", "max", "success"] = "mean"
    success: Threshold | None = None

    @model_validator(mode="after")
    def defined(self) -> Self:
        """Reject conflicting selectors and incomplete risk statements."""
        if (
            (self.statistic == "success") != (self.success is not None)
            or self.level is not None
            and self.node is not None
            or self.metric == "cost"
            and (
                self.node is not None
                or self.level is not None
                or self.tick is not None
            )
        ):
            raise ValueError("Ambiguous measure")
        return self


class Objective(Contract):
    """Utility is a weighted sum of oriented values or negative absolute errors."""

    name: Name
    measure: Measure
    direction: Direction
    weight: Scalar = Field(default=1.0, gt=0)
    target: Scalar | None = None

    @model_validator(mode="after")
    def distance(self) -> Self:
        """Targets represent distances to minimize."""
        if self.target is not None and self.direction != "min":
            raise ValueError("Target requires minimization")
        return self

    def orient(self, value: float) -> float:
        """Larger oriented values are preferred."""
        return value if self.direction == "max" else -value


class Constraint(Threshold):
    """Non-compensatory limit, independent of utility weights."""

    name: Name
    measure: Measure


class Problem(Contract):
    """A published search policy immutable across authorized resumptions."""

    version: Annotated[StrictInt, Field(ge=1, le=1)]
    solver: Name = "enumerate"
    solver_version: Version = "1"
    batch: Annotated[StrictInt, Field(ge=1, le=8)] = 4
    evaluations: Annotated[StrictInt, Field(ge=1, le=64)] = 16
    validation: Annotated[StrictInt, Field(ge=0, le=1024)] = 0
    decisions: Annotated[
        tuple[Decision, ...], Field(min_length=1, max_length=8)
    ]
    objectives: Annotated[
        tuple[Objective, ...], Field(min_length=1, max_length=4)
    ]
    constraints: Annotated[tuple[Constraint, ...], Field(max_length=8)] = ()
    cost_limit: Nonnegative | None = None

    @property
    def cardinality(self) -> int:
        """Count assignments without materializing the Cartesian product."""
        return prod(len(d.values) for d in self.decisions)

    def bind(
        self, observe: tuple[str, ...], horizon: int, levels: tuple[int, ...]
    ) -> None:
        """Require complete bindings in the published scenario program."""
        if self.cardinality > 1_000_000_000 or "cost" in observe:
            raise ValueError("Unsupported search space")
        for group in (self.decisions, self.objectives, self.constraints):
            if len({item.name for item in group}) != len(group):
                raise ValueError("Duplicate optimization identity")
        for item in (*self.objectives, *self.constraints):
            m = item.measure
            if (
                m.metric not in (*observe, "cost")
                or (m.tick or horizon) > horizon
                or m.level is not None
                and m.level not in levels
            ):
                raise ValueError("Unbound optimization measure")


class Opportunity(Contract):
    """A traceable signal, not a causal claim or permission to act."""

    node: Key
    depth: Level
    source: Name
    metric: Name
    value: float
    priority: float
    levers: Annotated[tuple[Name, ...], Field(max_length=32)]


class SolverContract(Contract):
    """Versioned scientific scope of a trusted candidate generator."""

    name: Name
    version: Version
    classes: tuple[Name, ...]
    capabilities: tuple[Name, ...]
    requirements: tuple[Name, ...]
    guarantees: tuple[Name, ...]


class Outcome(Contract):
    """Terminal mean in an authorized context, retaining its exact tree key."""

    node: Key
    depth: Level
    metric: Name
    value: float


class Score(Contract):
    """Comparable measurements for one independent cohort."""

    cost: Nonnegative
    utility: float
    objectives: dict[Name, float]
    constraints: dict[Name, float]
    feasible: StrictBool
    violations: tuple[Name, ...]
    uncertainty: dict[Name, float]
    success: dict[Name, float]
    outcomes: tuple[Outcome, ...]


class Candidate(Score):
    """A measured assignment. Feasibility alone does not certify optimality."""

    id: Name
    ordinal: Ordinal
    values: dict[Name, Scalar]
    gain: float


class Round(Contract):
    """A bounded proposal wave, including pre-simulation cost exclusions."""

    start: Count
    ordinals: Annotated[tuple[Ordinal, ...], Field(min_length=1, max_length=8)]
    rejected: tuple[Ordinal, ...]
    best: Name | None


class Search(Contract):
    """Evidence persisted within the enclosing signed and versioned partition report."""

    version: Literal[1] = 1
    problem: Digest
    solver: SolverContract
    stochastic: StrictBool
    status: Status
    cardinality: StrictInt
    evaluated: Count
    reused: Count
    work: Annotated[StrictInt, Field(ge=0, le=262144)]
    exhaustive: StrictBool
    opportunities: Annotated[tuple[Opportunity, ...], Field(max_length=32)]
    candidates: Annotated[tuple[Candidate, ...], Field(max_length=64)]
    frontier: tuple[Name, ...]
    selected: Name | None
    validation: Candidate | None
    baseline: Score
    validation_baseline: Score | None
    validation_start: StrictInt
    rounds: Annotated[tuple[Round, ...], Field(max_length=64)]
    proof: Digest


@dataclass(frozen=True, slots=True)
class Progress:
    """Search-only feedback, deliberately omitting validation measurements."""

    seen: frozenset[int]
    candidates: tuple[Candidate, ...]
    stochastic: bool


class Solver(Protocol):
    """Trusted, stateless ask port. The engine owns feasibility and all proofs."""

    @property
    def contract(self) -> SolverContract: ...
    def supports(self, problem: Problem, stochastic: bool) -> bool: ...
    def propose(
        self, problem: Problem, progress: Progress, limit: int
    ) -> tuple[int, ...]: ...
