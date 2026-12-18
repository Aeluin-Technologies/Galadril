"""Join a sealed GOL observation with isolated Amarth simulations."""

from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from math import isfinite
from random import Random
from statistics import fmean
from threading import Event
from typing import Protocol, runtime_checkable

from amarth.optimization_contract import Solver
from amarth.scenario import native_methods, simulate
from amarth.scenario_contract import (
    Data,
    Kernel,
    Method,
    Plan,
    Request,
    Result,
    Scope,
    Simulator,
    Stage,
)
from galadril_inference.partition.contracts import (
    Forecast,
    Node,
    Report,
    Snapshot,
)
from galadril_inference.partition.execution import (
    Job,
    PartitionModel,
    digest,
    execute,
)
from galadril_inference.partition.grouping import groups

from galadril_vision.adapters.opportunities import identify


def _number(value: object) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not isfinite(value)
        or abs(value) > 2**53 - 1
    ):
        raise ValueError("Non-numeric scenario observation")
    return float(value)


def _members(
    job: Job, report: Report, levels: tuple[int, ...]
) -> dict[str, tuple[int, ...]]:
    """Reconstruct only authorized memberships with the partition planner's exact keys."""
    members = {digest([])[:32]: tuple(range(len(job.snapshot.root)))}
    remaining = 262144
    expanded: set[tuple[str, int]] = set()
    for node in report.nodes:
        if node.depth > max(levels):
            continue
        if node.parent:
            parent = members.get(node.parent)
            index = (
                node.axis_index
                if node.axis_index is not None
                else node.depth - 1
            )
            if parent is None or not 0 <= index < len(job.plan.axes):
                raise ValueError("Invalid scenario path")
            if (node.parent, index) not in expanded:
                expanded.add((node.parent, index))
                axis = job.plan.axes[index]
                siblings = groups(
                    job.snapshot, parent, axis, job.spatial, remaining, 512
                )
                if siblings is None:
                    raise ValueError("Excessive scenario memberships")
                for bucket, rows in siblings:
                    identity: list[object] = [
                        node.parent,
                        axis.model_dump(),
                        bucket,
                    ]
                    if job.plan.crossed and job.plan.discovery is None:
                        identity.append(index)
                    members[digest(identity)[:32]] = rows
                    remaining -= len(rows)
        if node.key not in members or len(members[node.key]) != node.size:
            raise ValueError("Scenario partition mismatch")
    return {n.key: members[n.key] for n in report.nodes if n.depth in levels}


def _metric(name: str, node: Node, report: Report) -> object:
    table, sep, column = name.partition(".")
    if not sep:
        return node.estimate.values.get(name)
    tables = node.tables if node.parent else node.tables or report.tables
    rows = (tables or {}).get(table)
    if not rows or len(rows) != 1:
        raise ValueError("Ambiguous measurement")
    return rows[0].get(column)


def _scope(
    plan: Plan, job: Job, report: Report, node: Node, indices: tuple[int, ...]
) -> Scope:
    values: dict[str, float] = {}
    columns: dict[str, tuple[float, ...]] = {}
    curves: dict[str, tuple[float, ...]] = {}
    for var in plan.variables:
        if var.field:
            column = tuple(
                _number(job.snapshot.root[i].get(var.field)) for i in indices
            )
            columns[var.name] = column
            values[var.name] = fmean(column)
        elif var.metric:
            value = _metric(var.metric, node, report)
            if isinstance(value, Forecast):
                curves[var.name] = value.point
                values[var.name] = value.point[0]
            else:
                values[var.name] = _number(value)
        else:
            values[var.name] = _number(var.value)
    return Scope(
        node.key,
        node.depth,
        Data(columns, values, plan.horizon, curves, node.key),
    )


@dataclass(frozen=True, slots=True)
class _Replay:
    model: PartitionModel
    job: Job
    rows: tuple[int, ...]
    outputs: tuple[str, ...]

    def advance(
        self,
        inputs: Mapping[str, float],
        previous: Mapping[str, float],
        tick: int,
        rng: Random,
    ) -> Mapping[str, float]:
        """Run the original partition plan, replacing only the declared feature columns."""
        snapshot = Snapshot.model_validate(
            [{**self.job.snapshot.root[i], **inputs} for i in self.rows]
        )
        result = execute(
            self.model,
            self.job.plan,
            snapshot,
            spatial=self.job.spatial,
            scope=self.job.scope,
        )
        return {key: _number(result.aggregate.get(key)) for key in self.outputs}


@dataclass(frozen=True, slots=True)
class _Partition:
    model: PartitionModel
    job: Job
    rows: Mapping[str, tuple[int, ...]]

    @property
    def contract(self) -> Method:
        return Method(
            name="partition",
            version="1",
            capabilities=("pipeline_replay", "multiresolution"),
            assumptions=("constant_feature_replacement", "isolated_scope"),
            requirements=("published_estimator", "numeric_feature"),
            modifiable=("*",),
            execution="per_tick",
            semantics="simulated",
            uncertainty=(),
            stochastic=False,
            work=max(self.job.plan.budget, len(self.job.snapshot.root)),
        )

    def prepare(self, stage: Stage, data: Data) -> Kernel:
        """Forbid artifacts, external estimators, re-ranking and unbounded fanout."""
        plan = self.job.plan
        if (
            stage.options
            or plan.discovery
            or plan.forecast
            or plan.overrides
            or not stage.inputs.keys() <= set(plan.features)
        ):
            raise ValueError("Incompatible partition replay")
        return _Replay(
            self.model, self.job, self.rows[data.node], tuple(stage.outputs)
        )


@runtime_checkable
class ScenarioProvider(Protocol):
    """Optional extension point on a trusted estimator, independent of manifest data."""

    def scenario_methods(self) -> tuple[Simulator, ...]:
        """Declare additional immutable scientific adapters owned by this implementation."""
        ...


@runtime_checkable
class SolverProvider(Protocol):
    """Expose trusted solver implementations without dynamically importing plan data."""

    def optimization_solvers(self) -> tuple[Solver, ...]:
        """Supply versioned candidate generators to Amarth."""
        ...


def run_scenario(
    published: object,
    replacement: object,
    prior: object,
    model: PartitionModel,
    job: Job,
    report: Report,
    identity: tuple[str | None, ...],
    cancel: Event,
) -> Result:
    """Use only the authenticated replay, deployment and already loaded estimator."""
    plan = Plan.model_validate(published)
    if replacement is not None:
        if prior is None:
            raise ValueError("Scenario replay requires an authorized reference")
        plan = plan.replay(Request.model_validate(replacement))
    previous = Result.model_validate(prior) if prior is not None else None
    members = _members(job, report, plan.levels)
    if (
        len(members)
        * len(plan.observe)
        * (len(plan.variants) + 1)
        * plan.horizon
        > 512
    ):
        raise ValueError("Scenario projection too large")
    scopes = tuple(
        _scope(plan, job, report, n, members[n.key])
        for n in report.nodes
        if n.key in members
    )
    reference = digest(
        [
            identity,
            report.model_dump(mode="json"),
            plan.model_dump(mode="json", exclude={"variants"}),
        ]
    )
    extensions = (
        model.scenario_methods() if isinstance(model, ScenarioProvider) else ()
    )
    return simulate(
        plan,
        scopes,
        reference,
        cancel=cancel,
        methods=(
            *native_methods(),
            _Partition(model, job, members),
            *extensions,
        ),
        prior=previous,
        identify=partial(identify, plan, report, scopes),
        solvers=(
            model.optimization_solvers()
            if plan.optimization and isinstance(model, SolverProvider)
            else ()
        ),
    )
