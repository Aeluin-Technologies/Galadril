"""Versioned contracts for investigations on admitted scalar observations."""

from __future__ import annotations

from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from operator import not_
from typing import Annotated, Literal, Protocol, Self

import networkx as nx
import pandas as pd
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    model_validator,
)

from amarth.dossier import Digest, Dossier, assemble
from amarth.estimation.adjustment import Dag

type Name = Annotated[str, Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_]{0,62}$")]
type Scale = Annotated[StrictInt, Field(ge=1, le=96)]
type Status = Literal[
    "assumed",
    "invalidated",
    "associated",
    "identified",
    "estimated",
    "simulated",
    "abstained",
    "contradicted",
    "evaluated",
]


class _Contract(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        allow_inf_nan=False,
        hide_input_in_errors=True,
    )


class Variable(_Contract):
    """Align a scalar to an outcome bucket, optionally scoped to one admitted object."""

    name: Name
    feature: Annotated[
        str,
        Field(pattern=r"^[a-zA-Z0-9_:-]+\.[a-zA-Z0-9_.:-]+$", max_length=256),
    ]
    node: Annotated[str, Field(min_length=1, max_length=256)] | None = None
    lag: Annotated[StrictInt, Field(ge=0, le=96)] = 0


class Edge(_Contract):
    """A proposed structural direction, never inferred from an ontology relation."""

    source: Name
    target: Name


class Hypothesis(_Contract):
    """Retain a candidate DAG and its assumptions even after invalidation."""

    name: Name
    edges: Annotated[tuple[Edge, ...], Field(min_length=1, max_length=20)]
    latent: Annotated[tuple[Name, ...], Field(max_length=8)] = ()
    assumptions: Annotated[tuple[Name, ...], Field(max_length=16)] = ()
    status: Literal["assumed", "invalidated"] = "assumed"

    @property
    def nodes(self) -> set[str]:
        """Collect structural variables, including unobserved ones."""
        return {
            key for edge in self.edges for key in (edge.source, edge.target)
        }

    def order(self) -> tuple[str, ...]:
        """Reject cycles without silently revising the proposed mechanisms."""
        graph = TopologicalSorter[str]()
        for edge in self.edges:
            graph.add(edge.target, edge.source)
        try:
            return tuple(graph.static_order())
        except CycleError:
            raise ValueError("Cyclic hypothesis") from None

    def validate_scope(self, lags: dict[str, int]) -> None:
        """Check vocabulary and temporal ordering independently of the estimator."""
        self.order()
        if (
            len(set(self.edges)) != len(self.edges)
            or len(set(self.latent)) != len(self.latent)
            or set(self.latent) != self.nodes.difference(lags)
            or len(set(self.assumptions)) != len(self.assumptions)
        ):
            raise ValueError("Ambiguous causal graph")
        for edge in self.edges:
            if (
                edge.source in lags
                and edge.target in lags
                and lags[edge.source] < lags[edge.target]
            ):
                raise ValueError("Future parent")

    def adjustment_graph(self, treatment: str, outcome: str) -> Dag | str:
        """Admit only the observed-DAG profile used by the scalar providers.

        A private exogenous disturbance can be absorbed into the noise of its
        sole observed child. Refusal here leaves general identification open.
        """
        dag: Dag = nx.DiGraph()
        dag.add_edges_from((edge.source, edge.target) for edge in self.edges)
        for hidden in self.latent:
            if dag.in_degree(hidden) or dag.out_degree(hidden) != 1:
                return "latent_backdoor_not_excluded"
        dag.remove_nodes_from(self.latent)
        if (
            treatment not in dag
            or outcome not in dag
            or not nx.has_path(dag, treatment, outcome)
        ):
            return "no_directed_path"
        return dag


class Investigation(_Contract):
    """Immutable experiment binding a contrast, competing graphs and search budgets."""

    version: Annotated[StrictInt, Field(ge=1, le=1)]
    variables: Annotated[
        tuple[Variable, ...], Field(min_length=2, max_length=12)
    ]
    treatment: Name
    outcome: Name
    graphs: Annotated[tuple[Hypothesis, ...], Field(max_length=4)]
    control: StrictFloat
    intervention: StrictFloat
    scales: Annotated[tuple[Scale, ...], Field(min_length=1, max_length=3)] = (
        1,
    )
    independent_units: tuple[Name, ...] = Field(
        default=(), max_length=16, exclude_if=not_
    )
    discovery_lag: Annotated[StrictInt, Field(ge=0, le=6)] = 0
    resamples: Annotated[StrictInt, Field(ge=32, le=256)] = 64
    block_size: Annotated[StrictInt, Field(ge=1, le=96)] = 1
    seed: Annotated[StrictInt, Field(ge=0, le=2147483647)] = 0
    modifier: Name | None = None
    previous_run: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None
    max_samples: Annotated[StrictInt, Field(ge=16, le=8192)] = 4096
    max_objects: Annotated[StrictInt, Field(ge=0, le=32)] = 0
    max_candidates: Annotated[StrictInt, Field(ge=1, le=12)] = 6

    @model_validator(mode="after")
    def validate_design(self) -> Self:
        """Bound aggregate work and require unambiguous declarations."""
        lags = {v.name: v.lag for v in self.variables}
        bindings = {(v.feature, v.lag, v.node) for v in self.variables}
        if (
            len(lags) != len(self.variables)
            or len(bindings) != len(lags)
            or self.treatment not in lags
            or lags.get(self.outcome) != 0
            or self.treatment == self.outcome
            or self.intervention == self.control
        ):
            raise ValueError("Invalid contrast")
        if self.independent_units:
            self._validate_units()
        if self.modifier and (
            self.modifier not in lags
            or self.modifier in (self.treatment, self.outcome)
            or lags[self.modifier] < lags[self.treatment]
        ):
            raise ValueError("Invalid effect modifier")
        if len(set(self.scales)) != len(self.scales) or len(
            {g.name for g in self.graphs}
        ) != len(self.graphs):
            raise ValueError("Duplicate graph or scale")
        for graph in self.graphs:
            graph.validate_scope(lags)
        work = len(self.graphs) * len(self.scales) * self.resamples
        if work > 1024 or work * self.max_samples > 4194304:
            raise ValueError("Investigation exceeds refit budget")
        rows = (
            (3 if self.max_objects else 2) * self.max_candidates
            + 2
            + len(self.graphs) * (len(self.graphs) - 1) // 2
            + sum(
                2 * len(graph.edges) + len(graph.nodes) + 10
                for graph in self.graphs
            )
        )
        if rows * len(self.scales) > 512:
            raise ValueError("Investigation exceeds evidence budget")
        return self

    def _validate_units(self) -> None:
        """A simultaneous panel defines independent rows, never ordered time steps."""
        units = self.independent_units
        scopes = {(v.feature.partition(".")[0], v.node) for v in self.variables}
        columns = {
            f"{v.feature}_{unit}" for v in self.variables for unit in units
        }
        if (
            len(units) != len(set(units))
            or len(columns) != len(units) * len(self.variables)
            or len(scopes) != 1
            or any(v.lag for v in self.variables)
            or self.scales != (1,)
            or self.discovery_lag
            or self.block_size != 1
        ):
            raise ValueError("Invalid independent sampling units")

    @property
    def outcome_feature(self) -> str:
        """Return the sole feature authorized as the response."""
        return next(v.feature for v in self.variables if v.name == self.outcome)


class Method(_Contract):
    """Machine-readable scientific capabilities and conditions for reuse."""

    name: str
    version: str
    capabilities: tuple[str, ...]
    assumptions: tuple[str, ...]
    requirements: tuple[str, ...]
    identification: str
    estimation: str
    evaluation: tuple[str, ...]
    minimum_samples: int = Field(ge=2)


class Record(_Contract):
    """One typed piece of evidence at an explicit graph and resolution."""

    graph: str
    kind: str
    source: str
    target: str
    method: str
    status: Status
    detail: str = Field(max_length=2048)
    scale: Scale
    lag: int = Field(ge=0)
    samples: int = Field(ge=0)
    value: float | None = None
    lower: float | None = None
    upper: float | None = None
    probability: float | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def check_claim(self) -> Self:
        """Disallow numerical effects on abstention or one-sided interval pairs."""
        if self.status == "abstained" and any(
            v is not None
            for v in (self.value, self.lower, self.upper, self.probability)
        ):
            raise ValueError("An abstention has no effect")
        if (self.lower is None) != (self.upper is None) or (
            self.lower is not None
            and self.upper is not None
            and self.lower > self.upper
        ):
            raise ValueError("Invalid interval")
        return self


class Projection(_Contract):
    """Keep the original v1 analytic projection readable as historical evidence."""

    version: Literal[1] = 1
    plan: Investigation
    methods: tuple[Method, ...]
    evidence: Digest
    bucket_seconds: float = Field(gt=0)
    records: Annotated[tuple[Record, ...], Field(min_length=1, max_length=512)]


class Report(Projection):
    """Require the full proposal set before accepting a study for revision."""

    dossier: Dossier

    @model_validator(mode="after")
    def check_proposals(self) -> Self:
        """Recover the independent verdicts and references from archived evidence."""
        cohorts = tuple(p.cohort for p in self.dossier.proposals)
        if self.dossier != assemble(self, self.dossier, cohorts):
            raise ValueError("Inconsistent scientific dossier")
        return self


@dataclass(frozen=True, slots=True)
class Scope:
    """One private analytical frame and its original temporal coordinates."""

    plan: Investigation
    scale: int
    frame: pd.DataFrame
    graph: Hypothesis | None = None

    def record(
        self,
        method: Method,
        kind: str,
        status: Status,
        detail: str,
        *,
        source: str | None = None,
        target: str | None = None,
        lag: int | None = None,
        value: float | None = None,
        interval: tuple[float, float] | None = None,
        probability: float | None = None,
        samples: int | None = None,
    ) -> Record:
        """Bind every finding to the measured cohort and producing method."""
        origin = source or self.plan.treatment
        lags = {v.name: v.lag for v in self.plan.variables}
        destination = target or self.plan.outcome
        delay = (
            lags[origin] - lags[destination]
            if origin in lags and destination in lags
            else 0
        )
        return Record(
            graph=self.graph.name if self.graph else "",
            kind=kind,
            status=status,
            method=method.name,
            detail=detail,
            source=origin,
            target=target or self.plan.outcome,
            lag=delay if lag is None else lag,
            scale=self.scale,
            samples=len(self.frame) if samples is None else samples,
            value=value,
            lower=interval[0] if interval else None,
            upper=interval[1] if interval else None,
            probability=probability,
        )


class ScientificMethod(Protocol):
    """Trusted composition roots inject implementations, never pipeline import paths."""

    @property
    def contract(self) -> Method: ...

    def evaluate(self, scope: Scope) -> tuple[Record, ...]:
        """Return bounded evidence, including explicit unsupported cases."""
        ...
