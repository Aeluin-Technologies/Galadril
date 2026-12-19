"""Translate a validated policy revision to a reviewable search order."""

from amarth.decision_contract import Revision
from amarth.optimization_contract import Decision, Problem, Search
from amarth.scenario_contract import Result


def warm_start(
    result: Result, search: Search, candidate: str, revision: Revision
) -> Problem | None:
    """Prioritize evaluated choices on the same finite grid for explicit review.

    A reference can seed the search only when its constant belongs to the
    published domain. Never introduce a value or detach its original cost.
    """
    problem = result.plan.optimization
    if not problem:
        return None
    values = next(c.values for c in search.candidates if c.id == candidate)
    reference = {v.name: v.value for v in result.plan.variables}
    decisions: list[Decision] = []
    for decision in problem.decisions:
        preferred = [
            reference.get(decision.variable)
            if rule.arm == "reference"
            else values[decision.name]
            for rule in revision.rules
            if decision.node in (None, rule.node)
        ]
        order = sorted(
            range(len(decision.values)),
            key=lambda i: -preferred.count(decision.values[i]),
        )
        decisions.append(
            decision.model_copy(
                update={
                    "values": tuple(decision.values[i] for i in order),
                    "costs": tuple(decision.costs[i] for i in order)
                    if decision.costs
                    else (),
                }
            )
        )
    return Problem.model_validate({**dict(problem), "decisions": decisions})
