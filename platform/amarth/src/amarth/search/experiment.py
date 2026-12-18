"""Map solver coordinates to interventions and paired outcome measurements."""

from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from threading import Event

from amarth.intervention import Change
from amarth.optimization_contract import Candidate, Problem, Score
from amarth.optimization_scores import Samples, score
from amarth.optimization_solvers import assignment
from amarth.scenario_contract import Plan, Scope

type Batch = tuple[tuple[str, tuple[Change, ...]], ...]
type Evaluate = Callable[[Batch, int, int], Samples]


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
