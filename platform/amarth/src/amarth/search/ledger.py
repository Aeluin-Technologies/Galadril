"""Validate solver batches and restore complete, digest-bound search evidence."""

from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from json import dumps

from amarth.optimization_contract import (
    Candidate,
    Problem,
    Progress,
    Round,
    Score,
    Search,
    Solver,
)
from amarth.optimization_scores import Samples, frontier, score
from amarth.optimization_solvers import assignment, preference
from amarth.search.experiment import Experiment


def digest(value: object) -> str:
    """Hash canonical finite JSON for a problem or its search record."""
    return sha256(
        dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def proof(record: Search) -> str:
    """Exclude the proof itself from the checkpoint digest."""
    return digest(record.model_dump(mode="json", exclude={"proof"}))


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
class SearchLedger:
    """Committed rounds, measured candidates and work spent since resume."""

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


def resume(
    run: Experiment, previous: Search | None, identity: str, samples: Samples
) -> SearchLedger:
    """Restore only complete, disjoint rounds for the same problem."""
    if previous is None:
        baseline = score(
            run.problem, run.plan, run.scopes, samples, "reference", Fraction()
        )
        return SearchLedger([], [], set(), baseline)
    if previous.problem != identity or proof(previous) != previous.proof:
        raise ValueError("Optimization checkpoint mismatch")
    seen: set[int] = set()
    for wave in previous.rounds:
        _coordinate_check(
            run.problem, frozenset(seen), wave.ordinals, run.problem.batch
        )
        seen.update(wave.ordinals)
    if len(seen) != previous.evaluated:
        raise ValueError("Incomplete checkpoint")
    return SearchLedger(
        list(previous.rounds),
        list(previous.candidates),
        seen,
        previous.baseline,
    )
