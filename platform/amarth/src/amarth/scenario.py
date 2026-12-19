"""Execute deterministic paired cohorts on isolated numerical state."""

from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from math import fsum, isfinite
from random import Random
from threading import Event
from types import MappingProxyType
from typing import Protocol, runtime_checkable

from pydantic import Field

from amarth.optimization import Batch, Experiment, optimize
from amarth.optimization_contract import Opportunity, Problem, Solver
from amarth.optimization_scores import projection
from amarth.scenario_contract import (
    Change,
    Contract,
    Data,
    Kernel,
    Method,
    Name,
    Plan,
    Result,
    Scalar,
    Scope,
    Simulator,
    Stage,
    Table,
)
from amarth.scenario_methods import scientific_methods
from amarth.scenario_summary import SampleKey, summarize


@runtime_checkable
class _Randomness(Protocol):
    """Optional specialization of a stochastic method after binding its options."""

    @property
    def stochastic(self) -> bool: ...


class _Linear(Contract):
    weights: dict[Name, Scalar]
    bias: Scalar = 0
    noise: Scalar = Field(default=0, ge=0)

    @property
    def stochastic(self) -> bool:
        """A recurrence without innovations is deterministic."""
        return self.noise > 0

    def advance(
        self,
        inputs: Mapping[str, float],
        previous: Mapping[str, float],
        tick: int,
        rng: Random,
    ) -> Mapping[str, float]:
        draw = rng.gauss(0, self.noise) if self.noise else 0
        return {
            "result": fsum(v * inputs[name] for name, v in self.weights.items())
            + self.bias
            + draw
        }


class Linear:
    """A transparent recurrence for stress testing and exogenous shocks."""

    contract = Method(
        name="linear",
        version="1",
        capabilities=("recurrence", "monte_carlo", "stress"),
        assumptions=("affine_response", "independent_normal_innovations"),
        requirements=("complete_weights",),
        modifiable=("*",),
        execution="per_tick",
        semantics="simulated",
        uncertainty=("innovation",),
        stochastic=True,
    )

    def prepare(self, stage: Stage, data: Data) -> Kernel:
        """Bind exactly one coefficient per input."""
        kernel = _Linear.model_validate(stage.options)
        if (
            kernel.weights.keys() != stage.inputs.keys()
            or stage.outputs.keys() != {"result"}
        ):
            raise ValueError("Invalid response bindings")
        return kernel


def native_methods() -> tuple[Simulator, ...]:
    """Default wiring. Deployments can instead inject their own versioned adapters."""
    return Linear(), *scientific_methods()


def _bind(plan: Plan, methods: tuple[Simulator, ...]) -> tuple[Simulator, ...]:
    available = {(m.contract.name, m.contract.version): m for m in methods}
    if len(available) != len(methods):
        raise ValueError("Ambiguous method")
    controls = {v.name for v in plan.variables if v.mutable or v.spread}
    controls.update(link.into for link in plan.links)
    controls.update(name for s in plan.stages for name in s.outputs.values())
    result: list[Simulator] = []
    for stage in plan.stages:
        method = available.get((stage.method, stage.version))
        if not method:
            raise ValueError("Missing simulator")
        ports = method.contract.modifiable
        if "*" not in ports and any(
            name in controls and port not in ports
            for port, name in stage.inputs.items()
        ):
            raise ValueError("Read-only input")
        result.append(method)
    return tuple(result)


def _check_limits(
    plan: Plan, scopes: tuple[Scope, ...], methods: tuple[Method, ...]
) -> int:
    keys = {s.node for s in scopes}
    if (
        not keys
        or len(keys) != len(scopes)
        or set(plan.levels) != {s.depth for s in scopes}
    ):
        raise ValueError("Incomplete partition selection")
    if any(
        link.source not in keys or link.target not in keys
        for link in plan.links
    ) or any(
        c.node and c.node not in keys for v in plan.variants for c in v.changes
    ):
        raise ValueError("Unknown partition")
    extra = sum(
        n
        for v in plan.variants
        if (n := len({c.variable for c in v.changes})) > 1
    )
    runs = len(scopes) * plan.horizon * (1 + len(plan.variants) + extra)
    if (
        runs * plan.replications * sum(m.work for m in methods) > plan.budget
        or (len(plan.variants) + 1)
        * len(scopes)
        * plan.horizon
        * len(plan.observe)
        > 512
    ):
        raise ValueError("Scenario budget exceeded")
    for scope in scopes:
        if (
            set(scope.data.values) != {v.name for v in plan.variables}
            or scope.data.horizon != plan.horizon
        ):
            raise ValueError("Unbound reference")
        for var in plan.variables:
            value = _number(scope.data.values[var.name])
            if (var.min is not None and value < var.min) or (
                var.max is not None and value > var.max
            ):
                raise ValueError("Invalid reference value")
    return runs * plan.replications * sum(m.work for m in methods)


def _number(value: float) -> float:
    if isinstance(value, bool) or not isfinite(value) or abs(value) > 2**53 - 1:
        raise ValueError("Invalid simulated quantity")
    return float(value)


def _check(cancel: Event) -> None:
    if cancel.is_set():
        raise InterruptedError("Cancelled simulation")


@dataclass(frozen=True, slots=True)
class _Trial:
    arm: str
    omitted: str
    changes: tuple[Change, ...]


def _trials(plan: Plan, reused: Mapping[str, object]) -> Iterator[_Trial]:
    if "reference" not in reused:
        yield _Trial("reference", "", ())
    for arm in plan.variants:
        if arm.name in reused:
            continue
        yield _Trial(arm.name, "", arm.changes)
        controls = {c.variable for c in arm.changes}
        if len(controls) > 1:
            for control in sorted(controls):
                yield _Trial(
                    arm.name,
                    control,
                    tuple(c for c in arm.changes if c.variable != control),
                )


type State = dict[str, float]
type Kernels = Mapping[str, tuple[Kernel, ...]]


def _initial(plan: Plan, scope: Scope, replica: int) -> State:
    values = dict(scope.data.values)
    for var in plan.variables:
        if var.spread:
            rng = Random(
                f"{plan.seed}:{replica}:{scope.node}:initial:{var.name}"
            )
            values[var.name] = _number(rng.gauss(values[var.name], var.spread))
    return values


def _advance(
    plan: Plan,
    node: str,
    kernels: tuple[Kernel, ...],
    seed: str,
    tick: int,
    initial: State,
    prior: Mapping[str, State],
    trial: _Trial,
) -> State:
    old = prior[node]
    state = initial.copy()
    for stage in plan.stages:
        for name in stage.outputs.values():
            state[name] = old[name]
    if tick > 1:
        for link in plan.links:
            if node == link.target:
                state[link.into] = _number(
                    state[link.into]
                    + prior[link.source][link.variable] * link.weight
                )
    for change in trial.changes:
        if (
            (not change.node or node == change.node)
            and change.at <= tick <= (change.until or plan.horizon)
            and (not change.when or change.when.holds(old))
        ):
            state[change.variable] = change.value

    for stage, kernel in zip(plan.stages, kernels, strict=True):
        inputs = {port: state[name] for port, name in stage.inputs.items()}
        previous = {port: old[name] for port, name in stage.outputs.items()}
        rng = Random(f"{seed}:{node}:{stage.id}:{tick}")
        result = kernel.advance(
            MappingProxyType(inputs), MappingProxyType(previous), tick, rng
        )
        if result.keys() != stage.outputs.keys():
            raise ValueError("Invalid output ports")
        for port, name in stage.outputs.items():
            state[name] = _number(result[port])
    return state


def _replicate(
    plan: Plan,
    scopes: tuple[Scope, ...],
    kernels: Kernels,
    trials: tuple[_Trial, ...],
    replica: int,
    cancel: Event,
) -> dict[SampleKey, float]:
    initial = {s.node: _initial(plan, s, replica) for s in scopes}
    samples: dict[SampleKey, float] = {}
    for trial in trials:
        prior = initial
        for tick in range(1, plan.horizon + 1):
            _check(cancel)
            prior = {
                node: _advance(
                    plan,
                    node,
                    kernels[node],
                    f"{plan.seed}:{replica}",
                    tick,
                    values,
                    prior,
                    trial,
                )
                for node, values in initial.items()
            }
            if trial.omitted and tick != plan.horizon:
                continue
            for node, state in prior.items():
                for metric in plan.observe:
                    samples[trial.arm, trial.omitted, node, metric, tick] = (
                        state[metric]
                    )
    return samples


def _reuse(
    plan: Plan,
    reference: str,
    methods: tuple[Method, ...],
    prior: Result | None,
) -> dict[str, dict[str, Table]]:
    if prior is None:
        return {}
    if (
        prior.reference != reference
        or prior.methods != methods
        or prior.plan.model_dump(exclude={"variants"})
        != plan.model_dump(exclude={"variants"})
    ):
        raise ValueError("Reference mismatch")

    def controls(program: Plan) -> dict[str, tuple[Change, ...]]:
        return {
            arm.name: tuple(
                c
                if c.until is not None
                else c.model_copy(update={"until": program.horizon})
                for c in arm.changes
            )
            for arm in program.variants
        }

    previous = controls(prior.plan)
    arms = (
        "reference",
        *(
            name
            for name, changes in controls(plan).items()
            if previous.get(name) == changes
        ),
    )
    return {
        arm: {
            name: selected
            for name, rows in prior.tables.items()
            if name != "scenario_solutions"
            if (selected := [row for row in rows if row["scenario"] == arm])
        }
        for arm in arms
    }


def simulate(
    plan: Plan,
    scopes: tuple[Scope, ...],
    reference: str,
    *,
    cancel: Event | None = None,
    methods: tuple[Simulator, ...] | None = None,
    prior: Result | None = None,
    solvers: tuple[Solver, ...] = (),
    identify: Callable[
        [tuple[Method, ...], dict[str, Table]],
        tuple[tuple[Opportunity, ...], Problem | None],
    ]
    | None = None,
) -> Result:
    """Run bounded waves in replica order. A prior must be reauthorized before reuse."""
    stop = cancel or Event()
    _check(stop)
    adapters = _bind(plan, native_methods() if methods is None else methods)
    contracts = tuple(m.contract for m in adapters)
    committed = _check_limits(plan, scopes, contracts)
    reused = _reuse(plan, reference, contracts, prior)
    trials = tuple(_trials(plan, reused))
    kernels: dict[str, tuple[Kernel, ...]] = {}
    if trials or plan.optimization:
        for scope in scopes:
            _check(stop)
            data = Data(
                MappingProxyType(dict(scope.data.columns)),
                MappingProxyType(dict(scope.data.values)),
                plan.horizon,
                MappingProxyType(dict(scope.data.curves)),
                scope.node,
            )
            kernels[scope.node] = tuple(
                m.prepare(s, data)
                for m, s in zip(adapters, plan.stages, strict=True)
            )
    with ThreadPoolExecutor(max_workers=plan.workers) as pool:

        def collect(
            arms: tuple[_Trial, ...], offset: int, count: int
        ) -> dict[SampleKey, list[float]]:
            samples: dict[SampleKey, list[float]] = {}
            for start in range(offset, offset + count, plan.workers):
                _check(stop)
                wave = [
                    pool.submit(
                        _replicate, plan, scopes, kernels, arms, index, stop
                    )
                    for index in range(
                        start, min(start + plan.workers, offset + count)
                    )
                ]
                for future in wave:
                    for key, value in future.result().items():
                        samples.setdefault(key, []).append(value)
            return samples

        def evaluate(
            batch: Batch, offset: int, count: int
        ) -> dict[SampleKey, list[float]]:
            return collect(
                tuple(_Trial(name, "", changes) for name, changes in batch),
                offset,
                count,
            )

        observed = collect(trials, 0, plan.replications) if trials else {}
        _check(stop)
        tables = summarize(plan, scopes, contracts, observed, reused)
        opportunities, proposal = (
            identify(contracts, tables) if identify else ((), None)
        )
        search = None
        if plan.optimization:
            if prior and not prior.optimization:
                raise ValueError("Missing optimization checkpoint")
            stochastic = any(v.spread for v in plan.variables) or any(
                method.stochastic
                and (not isinstance(kernel, _Randomness) or kernel.stochastic)
                for row in kernels.values()
                for method, kernel in zip(contracts, row, strict=True)
            )
            unit = len(scopes) * plan.horizon * sum(m.work for m in contracts)
            run = Experiment(
                plan,
                scopes,
                plan.optimization,
                evaluate,
                unit,
                stochastic,
                stop,
            )
            search = optimize(
                run,
                reference,
                contracts,
                solvers,
                opportunities,
                observed,
                prior.optimization if prior else None,
                plan.budget - committed,
            )
            if search.candidates:
                tables["scenario_solutions"] = projection(
                    search.candidates, search.frontier, search.selected
                )
    _check(stop)
    return Result(
        reference=reference,
        plan=plan,
        methods=contracts,
        tables=tables,
        reused=tuple(reused),
        optimization=search,
        opportunities=() if search else opportunities,
        proposal=proposal,
    )
