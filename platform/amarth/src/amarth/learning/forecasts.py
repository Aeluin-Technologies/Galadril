"""Bind the preregistered population to independent scenario forecasts."""

from amarth.decision_contract import DecisionProtocol, Forecast
from amarth.optimization_contract import Candidate, Score, Search
from amarth.scenario_contract import Plan


def _probability(
    plan: Plan, score: Score, protocol: DecisionProtocol, node: str
) -> float | None:
    """Never use a pooled success fraction as a forecast for an individual scope."""
    problem = plan.optimization
    if not problem:
        return None
    for goal in (*problem.objectives, *problem.constraints):
        m = goal.measure
        if (
            not m.success
            or m.metric != protocol.indicator
            or m.tick not in (None, plan.horizon)
        ):
            continue
        if (
            m.success.op != ("le" if protocol.objective == "min" else "ge")
            or m.success.threshold != protocol.threshold
        ):
            continue
        scopes = [
            o.node
            for o in score.outcomes
            if o.metric == m.metric
            and m.node in (None, o.node)
            and m.level in (None, o.depth)
        ]
        if scopes == [node]:
            if goal in problem.objectives:
                return score.success[goal.name]
            return score.constraints[goal.name]
    return None


def feasible(search: Search) -> tuple[Candidate, ...]:
    """Require independent validation before retaining a stochastic choice."""
    if search.stochastic:
        holdout = search.validation
        if not holdout or not holdout.feasible or holdout.id != search.selected:
            raise ValueError("No independently validated recommendation")
        return (holdout,)
    return tuple(c for c in search.candidates if c.feasible)


def forecasts(
    plan: Plan, search: Search, protocol: DecisionProtocol
) -> tuple[Forecast, ...]:
    """Keep admission and prediction at the same observation grain."""
    choices = feasible(search)
    if not choices or not (search.selected or search.exhaustive):
        raise ValueError("No admissible alternative")
    baseline = (
        search.validation_baseline if search.stochastic else search.baseline
    )
    if not baseline:
        raise ValueError("Missing validation reference")
    records: list[Forecast] = []
    arms: list[tuple[str, Score]] = [("reference", baseline)]
    arms.extend((c.id, c) for c in choices)
    for candidate, score in arms:
        outcomes = [
            o
            for o in score.outcomes
            if o.metric == protocol.indicator and o.node in protocol.nodes
        ]
        if {o.node for o in outcomes} != set(protocol.nodes):
            raise ValueError("Unbound protocol population")
        for outcome in outcomes:
            records.append(
                Forecast(
                    node=outcome.node,
                    depth=outcome.depth,
                    candidate=candidate,
                    mean=outcome.value,
                    probability=_probability(
                        plan, score, protocol, outcome.node
                    )
                    if search.stochastic
                    else None,
                    cost=score.cost,
                    origin="validation" if search.stochastic else "search",
                )
            )
    return tuple(records)
