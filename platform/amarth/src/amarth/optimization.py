"""Bounded ask/evaluate/tell loop over a pinned Scenario Engine reference."""

from amarth.optimization_contract import (
    Opportunity,
    Problem,
    Search,
    Solver,
    Status,
)
from amarth.optimization_scores import Samples, frontier
from amarth.optimization_solvers import bind_solver, preference
from amarth.scenario_contract import Method
from amarth.search.experiment import Batch, Evaluate, Experiment
from amarth.search.ledger import digest, proof, resume

__all__ = ["Batch", "Evaluate", "Experiment", "optimize"]


def _status(
    problem: Problem, exhaustive: bool, stochastic: bool, selected: str | None
) -> Status:
    if not exhaustive or stochastic:
        return "approximate" if selected else "indeterminate"
    if not selected:
        return "infeasible"
    return "optimal" if len(problem.objectives) == 1 else "pareto"


def optimize(
    run: Experiment,
    reference: str,
    methods: tuple[Method, ...],
    extensions: tuple[Solver, ...],
    opportunities: tuple[Opportunity, ...],
    samples: Samples,
    previous: Search | None,
    remaining: int,
) -> Search:
    """Spend only the uncommitted scenario budget and reserve independent validation."""
    problem = run.problem
    nodes = {s.node for s in run.scopes}
    selectors = [d.node for d in problem.decisions] + [
        item.measure.node
        for item in (*problem.objectives, *problem.constraints)
    ]
    if any(n is not None and n not in nodes for n in selectors):
        raise ValueError("Unknown optimization scope")
    if run.stochastic and not problem.validation:
        raise ValueError("Independent validation required")
    solver = bind_solver(problem, run.stochastic, extensions)
    identity = digest(
        [
            reference,
            problem.model_dump(mode="json"),
            solver.contract.model_dump(mode="json"),
            [m.model_dump(mode="json") for m in methods],
            run.stochastic,
        ]
    )
    ledger = resume(run, previous, identity, samples)
    reused = len(ledger.seen)
    reserve = 2 * run.unit * problem.validation
    stop = min(problem.cardinality, reused + problem.evaluations, 64)
    while len(ledger.seen) < stop:
        affordable = (remaining - reserve - ledger.work) // (
            run.unit * run.plan.replications
        )
        if affordable <= 0:
            if len(ledger.seen) == reused:
                raise ValueError("Optimization budget exceeded")
            break
        ledger.advance(
            run, solver, min(stop - len(ledger.seen), problem.batch, affordable)
        )
    evaluated = len(ledger.seen)
    boundary = frontier(problem, ledger.candidates)
    leader = min(boundary, key=preference, default=None)
    selected = leader.id if leader else None
    validation = None
    validation_baseline = None
    validation_start = 1024 + 1024 * evaluated
    if leader and problem.validation:
        if previous and evaluated == reused:
            validation, validation_baseline = (
                previous.validation,
                previous.validation_baseline,
            )
            if (
                not validation
                or validation.id != leader.id
                or not validation_baseline
            ):
                raise ValueError("Invalid validation checkpoint")
        else:
            validation, validation_baseline = run.validate(
                leader, validation_start
            )
            ledger.work += reserve
        if not validation.feasible:
            selected = None
    if run.cancel.is_set():
        raise InterruptedError("Cancelled optimization")
    exhaustive = evaluated == problem.cardinality
    record = Search(
        problem=identity,
        solver=solver.contract,
        stochastic=run.stochastic,
        status=_status(problem, exhaustive, run.stochastic, selected),
        cardinality=problem.cardinality,
        evaluated=evaluated,
        reused=reused,
        work=ledger.work,
        exhaustive=exhaustive,
        opportunities=opportunities,
        candidates=tuple(ledger.candidates),
        frontier=tuple(c.id for c in boundary),
        selected=selected,
        validation=validation,
        baseline=ledger.baseline,
        validation_baseline=validation_baseline,
        validation_start=validation_start,
        rounds=tuple(ledger.rounds),
        proof="0" * 64,
    )
    return record.model_copy(update={"proof": proof(record)})
