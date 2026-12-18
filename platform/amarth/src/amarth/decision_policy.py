"""Poststratified randomized contrasts and cost-sensitive policy learning."""

from collections import defaultdict
from dataclasses import dataclass
from math import fsum, sqrt
from statistics import fmean, variance

from amarth.decision_contract import (
    Arm,
    DecisionProtocol,
    Effect,
    Forecast,
    Observation,
    Policy,
    Revision,
)

type Cell = tuple[str, str]
type Groups = dict[Cell, list[Observation]]


def stratify(samples: tuple[Observation, ...]) -> Groups:
    """Condition only on pre-action attributes declared in the design."""
    groups: defaultdict[Cell, list[Observation]] = defaultdict(list)
    for row in samples:
        groups[row.node, row.context].append(row)
    return dict(sorted(groups.items()))


def support(
    protocol: DecisionProtocol,
    groups: Groups,
    revision: Revision | None,
) -> tuple[str, ...]:
    """Require independent replications and exchangeable assignment within cells."""
    issues: set[str] = set()
    if {node for node, _ in groups} != set(protocol.nodes):
        issues.add("missing_scope")
    if len(groups) > 32:
        issues.add("sparse_strata")
    if (
        revision
        and {(r.node, r.context) for r in revision.rules} != groups.keys()
    ):
        issues.add("context_shift")
    for group in groups.values():
        probabilities = {x.propensity for x in group}
        if len(probabilities) != 1 or not probabilities.isdisjoint(
            (None, 0, 1)
        ):
            issues.add("invalid_propensity")
        chosen = sum(x.arm == "chosen" for x in group)
        if min(chosen, len(group) - chosen) < 2:
            issues.add("insufficient_overlap")
    return tuple(sorted(issues))


@dataclass(frozen=True, slots=True)
class Contrast:
    """Node-specific utility paired with the natural-unit treatment effect."""

    estimate: Effect
    current: float


def contrasts(
    protocol: DecisionProtocol,
    forecasts: dict[tuple[str, Arm], Forecast],
    groups: Groups,
) -> tuple[Contrast, ...]:
    """Estimate means under complete randomized assignment within each stratum."""
    direction = 1 if protocol.objective == "max" else -1
    results: list[Contrast] = []
    for (node, context), rows in groups.items():
        values: defaultdict[Arm, list[float]] = defaultdict(list)
        for row in rows:
            if row.value is None:
                raise ValueError("Incomplete contrast")
            values[row.arm].append(row.value)
        chosen, reference = fmean(values["chosen"]), fmean(values["reference"])
        current = (
            direction * chosen
            - protocol.cost_weight * forecasts[node, "chosen"].cost
        )
        other = (
            direction * reference
            - protocol.cost_weight * forecasts[node, "reference"].cost
        )
        se = sqrt(fsum(variance(y) / len(y) for y in values.values()))
        results.append(
            Contrast(
                Effect(
                    node=node,
                    context=context,
                    count=len(rows),
                    chosen=chosen,
                    reference=reference,
                    effect=chosen - reference,
                    se=se,
                    gain=current - other,
                    preferred="chosen" if current >= other else "reference",
                ),
                current,
            )
        )
    return tuple(results)


def aggregate(effects: tuple[Effect, ...]) -> tuple[float, float]:
    """Poststratify to the realized cohort, conditioning on its fixed composition."""
    n = sum(c.count for c in effects)
    return (
        fsum(c.effect * c.count for c in effects) / n,
        sqrt(fsum((c.se * c.count) ** 2 for c in effects)) / n,
    )


def compare(
    results: tuple[Contrast, ...], revision: Revision | None
) -> tuple[tuple[Policy, ...], float]:
    """Optimize empirical net utility over contextual binary rules.

    Regret and value of observing context use an in-sample oracle. These
    plug-in quantities can be optimistic. A frozen policy is scored on its
    own allocations even if the preferred action changed on validation.
    """
    effects = tuple(c.estimate for c in results)
    n = sum(c.count for c in effects)
    current = fsum(c.current * c.estimate.count for c in results) / n
    reference = fsum(-c.gain * c.count for c in effects) / n
    oracle = fsum(max(0.0, -c.gain) * c.count for c in effects) / n

    def value(name: str, switched: tuple[Effect, ...]) -> Policy:
        gain = fsum(-c.gain * c.count for c in switched) / n
        return Policy(
            name=name,
            value=current + gain,
            gain=gain,
            regret=max(0.0, oracle - gain),
            se=sqrt(fsum((c.se * c.count) ** 2 for c in switched)) / n,
        )

    if revision:
        rule = {(r.node, r.context): r.arm for r in revision.rules}
        if len(rule) != len(revision.rules):
            raise ValueError("Duplicate policy stratum")
    else:
        rule = {(c.node, c.context): c.preferred for c in effects}
    switched = tuple(
        c for c in effects if rule[c.node, c.context] == "reference"
    )
    policies = (
        value("chosen", ()),
        value("reference", effects),
        value("contextual", switched),
    )
    return policies, max(0.0, oracle - max(0.0, reference))
