"""Bounded ask/evaluate/tell loop over a pinned Scenario Engine reference."""

from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from json import dumps
from threading import Event

from amarth.intervention import Change
from amarth.optimization_contract import (
    Candidate,
    Opportunity,
    Problem,
    Progress,
    Round,
    Score,
    Search,
    Solver,
    Status,
)
from amarth.optimization_scores import Samples, frontier, score
from amarth.optimization_solvers import assignment, bind_solver, preference
from amarth.scenario_contract import Method, Plan, Scope

type Batch = tuple[tuple[str, tuple[Change, ...]], ...]
type Evaluate = Callable[[Batch, int, int], Samples]


def _digest(value: object) -> str:
    return sha256(
        dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def _proof(record: Search) -> str:
    return _digest(record.model_dump(mode="json", exclude={"proof"}))


@dataclass(frozen=True, slots=True)
class Experiment:
    """Numerical access only. The enclosing scenario owns the kernels and workers."""

    plan: Plan
    scopes: tuple[Scope, ...]
    problem: Problem
    evaluate: Evaluate
    unit: int
    stochastic: bool
    cancel: Event

    def trial(self, ordinal: int) -> tuple[str, tuple[Change, ...]]:
        """Only published domain entries can become interventions."""
        values, _ = assignment(self.problem, ordinal)
        return "c" + str(ordinal), tuple(
            d.assignment(values[d.name]) for d in self.problem.decisions
        )

    def measure(
        self, samples: Samples, ordinal: int, baseline: Score
    ) -> Candidate:
        """Always subtract the corresponding cohort reference."""
        values, cost = assignment(self.problem, ordinal)
        name = "c" + str(ordinal)
        result = score(
            self.problem, self.plan, self.scopes, samples, name, cost
        )
        return Candidate(
            id=name,
            ordinal=ordinal,
            values=values,
            gain=result.utility - baseline.utility,
            cost=result.cost,
            utility=result.utility,
            objectives=result.objectives,
            constraints=result.constraints,
            feasible=result.feasible,
            violations=result.violations,
            uncertainty=result.uncertainty,
            success=result.success,
            outcomes=result.outcomes,
        )

    def validate(
        self, choice: Candidate, start: int
    ) -> tuple[Candidate, Score]:
        """Fresh paired draws for exactly one frozen finalist, with no second choice."""
        samples = self.evaluate(
            (("reference", ()), self.trial(choice.ordinal)),
            start,
            self.problem.validation,
        )
        baseline = score(
            self.problem,
            self.plan,
            self.scopes,
            samples,
            "reference",
            Fraction(),
        )
        return self.measure(samples, choice.ordinal, baseline), baseline


def _coordinate_check(
    problem: Problem, seen: frozenset[int], wave: tuple[int, ...], limit: int
) -> None:
    if (
        not 1 <= len(wave) <= limit
        or any(
            type(i) is not int or i < 0 or i >= problem.cardinality or i in seen
            for i in wave
        )
        or len(set(wave)) != len(wave)
    ):
        raise ValueError("Invalid solver batch")


@dataclass(slots=True)
class _Ledger:
    rounds: list[Round]
    candidates: list[Candidate]
    seen: set[int]
    baseline: Score
    work: int = 0

    def advance(self, run: Experiment, solver: Solver, limit: int) -> None:
        """Audit all proposals, including rejected commitments, before simulation."""
        if run.cancel.is_set():
            raise InterruptedError("Cancelled optimization")
        problem = run.problem
        progress = Progress(
            frozenset(self.seen),
            tuple(c.model_copy(deep=True) for c in self.candidates),
            run.stochastic,
        )
        wave = solver.propose(problem, progress, limit)
        _coordinate_check(problem, progress.seen, wave, limit)
        cap = (
            Fraction(str(problem.cost_limit))
            if problem.cost_limit is not None
            else None
        )
        rejected = tuple(
            i
            for i in wave
            if cap is not None and assignment(problem, i)[1] > cap
        )
        accepted = tuple(i for i in wave if i not in rejected)
        if accepted:
            samples = run.evaluate(
                tuple(run.trial(i) for i in accepted), 0, run.plan.replications
            )
            self.work += len(accepted) * run.plan.replications * run.unit
            self.candidates.extend(
                run.measure(samples, i, self.baseline) for i in accepted
            )
        leader = min(
            frontier(problem, self.candidates), key=preference, default=None
        )
        self.rounds.append(
            Round(
                start=len(self.seen),
                ordinals=wave,
                rejected=rejected,
                best=leader.id if leader else None,
            )
        )
        self.seen.update(wave)


def _resume(
    run: Experiment, previous: Search | None, identity: str, samples: Samples
) -> _Ledger:
    if previous is None:
        baseline = score(
            run.problem, run.plan, run.scopes, samples, "reference", Fraction()
        )
        return _Ledger([], [], set(), baseline)
    if previous.problem != identity or _proof(previous) != previous.proof:
        raise ValueError("Optimization checkpoint mismatch")
    seen: set[int] = set()
    for wave in previous.rounds:
        _coordinate_check(
            run.problem, frozenset(seen), wave.ordinals, run.problem.batch
        )
        seen.update(wave.ordinals)
    if len(seen) != previous.evaluated:
        raise ValueError("Incomplete checkpoint")
    return _Ledger(
        list(previous.rounds),
        list(previous.candidates),
        seen,
        previous.baseline,
    )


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
    identity = _digest(
        [
            reference,
            problem.model_dump(mode="json"),
            solver.contract.model_dump(mode="json"),
            [m.model_dump(mode="json") for m in methods],
            run.stochastic,
        ]
    )
    ledger = _resume(run, previous, identity, samples)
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
    return record.model_copy(update={"proof": _proof(record)})
