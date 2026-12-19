"""Deterministic traversal of finite policy lattices without materializing the grid."""

from collections.abc import Iterator
from fractions import Fraction
from itertools import chain, islice

from amarth.optimization_contract import (
    Candidate,
    Problem,
    Progress,
    Solver,
    SolverContract,
)

_CLASSES = (
    "finite",
    "combinatorial",
    "simulation",
    "multiobjective",
    "robust",
    "stochastic",
)


def assignment(
    problem: Problem, ordinal: int
) -> tuple[dict[str, float], Fraction]:
    """Decode lexicographic coordinates with the final decision varying fastest."""
    if type(ordinal) is not int or not 0 <= ordinal < problem.cardinality:
        raise ValueError("Invalid solver coordinate")
    values: dict[str, float] = {}
    cost = Fraction()
    for decision in reversed(problem.decisions):
        ordinal, index = divmod(ordinal, len(decision.values))
        values[decision.name] = decision.values[index]
        if decision.costs:
            cost += Fraction(str(decision.costs[index]))
    return values, cost


def _remaining(problem: Problem, progress: Progress) -> Iterator[int]:
    return (i for i in range(problem.cardinality) if i not in progress.seen)


class Enumeration:
    """Lazy exhaustive baseline, with an explicit incomplete prefix on interruption."""

    contract = SolverContract(
        name="enumerate",
        version="1",
        classes=_CLASSES,
        capabilities=("batch", "resume", "lexicographic"),
        requirements=("finite_domains",),
        guarantees=("unique", "complete_if_exhausted"),
    )

    def supports(self, problem: Problem, stochastic: bool) -> bool:
        """All validated finite policy spaces have a stable enumeration."""
        return problem.cardinality >= 1

    def propose(
        self, problem: Problem, progress: Progress, limit: int
    ) -> tuple[int, ...]:
        """Resume from the exact set, including cost-pruned choices."""
        return tuple(islice(_remaining(problem, progress), limit))


def preference(candidate: Candidate) -> tuple[bool, int, float, float, int]:
    """Prioritize feasibility, then utility and inexpensive stable ties."""
    return (
        not candidate.feasible,
        len(candidate.violations),
        -candidate.utility,
        candidate.cost,
        candidate.ordinal,
    )


def _neighborhood(problem: Problem, progress: Progress) -> Iterator[int]:
    """Refine the best measured regions, halving ordered grid strides after each wave."""
    size = problem.cardinality
    yield 0
    yield size - 1
    yield size // 2
    leaders = sorted(progress.candidates, key=preference)[:3]
    scale = 1 << min(6, len(progress.seen) // problem.batch + 1)
    for leader in leaders:
        stride = 1
        for axis in reversed(problem.decisions):
            width = len(axis.values)
            index = (leader.ordinal // stride) % width
            step = max(1, width // scale)
            for delta in (-step, step):
                if 0 <= index + delta < width:
                    yield leader.ordinal + delta * stride
            stride *= width
    # Cover separated regions even on sparse or cost-rejected fronts.
    for divider in (4, 8, 16, 32, 64):
        for i in range(1, divider, 2):
            yield size * i // divider


class Adaptive(Enumeration):
    """Feedback-guided refinement in declared order, with an enumeration fallback."""

    contract = SolverContract(
        name="adaptive",
        version="1",
        classes=_CLASSES,
        capabilities=("batch", "resume", "multiresolution", "local_refinement"),
        requirements=("finite_domains", "ordered_values"),
        guarantees=("unique", "complete_if_exhausted"),
    )

    def propose(
        self, problem: Problem, progress: Progress, limit: int
    ) -> tuple[int, ...]:
        """Allocate successive bounded batches near promising policies."""
        seen = set(progress.seen)
        result: list[int] = []
        for ordinal in chain(
            _neighborhood(problem, progress), _remaining(problem, progress)
        ):
            if ordinal not in seen:
                result.append(ordinal)
                seen.add(ordinal)
                if len(result) == limit:
                    break
        return tuple(result)


def bind_solver(
    problem: Problem, stochastic: bool, extensions: tuple[Solver, ...]
) -> Solver:
    """Only trusted factories may contribute an implementation to this deployment."""
    adapters: tuple[Solver, ...] = (Enumeration(), Adaptive(), *extensions)
    installed = {(s.contract.name, s.contract.version): s for s in adapters}
    solver = installed.get((problem.solver, problem.solver_version))
    if (
        len(installed) != len(adapters)
        or not solver
        or not solver.supports(problem, stochastic)
    ):
        raise ValueError("Missing, ambiguous or incompatible solver")
    return solver
