"""Prospective study decisions over an already authorized parent and a new design."""

from __future__ import annotations

from itertools import combinations
from operator import not_
from typing import TYPE_CHECKING, Annotated, Literal, Self

import networkx as nx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from amarth.estimation.adjustment import Dag

if TYPE_CHECKING:
    from amarth.experiment import Hypothesis, Investigation, Report

type FollowUp = Literal[
    "review_invalidation",
    "collect_complete_cases",
    "investigate_shared_causes",
    "justify_assumptions",
    "check_treatment_support",
    "independent_intervention_contrast",
    "review_method_requirements",
]


class _Frozen(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, hide_input_in_errors=True
    )


class Continuity(_Frozen):
    """Reference an unfinished check, without borrowing an estimate."""

    graph: str
    scale: int
    parent_proposal: Annotated[int, Field(ge=0, lt=12)] | None
    open_check: FollowUp | None


class Separation(_Frozen):
    """One Markov implication to challenge on a fresh, admissible sample."""

    variables: tuple[str, str]
    given: tuple[()] | tuple[str]
    implied_by: str


class Probe(_Frozen):
    """Keep tied implications without presenting an arbitrary first choice."""

    left: str
    right: str
    witness: Separation | None
    reason: Literal[
        "markov_implication",
        "no_common_pair",
        "bounded_search_exhausted",
        "unranked_alternatives",
    ]
    alternatives: tuple[Separation, ...] = Field(
        default=(), max_length=660, exclude_if=not_
    )

    @model_validator(mode="after")
    def check_choice(self) -> Self:
        """A single recommendation and an unranked set are mutually exclusive."""
        if (self.witness is not None) != (self.reason == "markov_implication"):
            raise ValueError("Invalid measurement recommendation")
        if self.reason == "unranked_alternatives":
            sizes = {len(item.given) for item in self.alternatives}
            if (
                len(sizes) != 1
                or len(set(self.alternatives)) != len(self.alternatives)
                or len(self.alternatives) < 2
            ):
                raise ValueError("Invalid measurement alternatives")
        elif self.alternatives:
            raise ValueError("Unexpected measurement alternatives")
        return self


class RevisionPlan(_Frozen):
    """A prospective decision. The owner must independently replay both inputs."""

    version: Literal[1, 2]
    predecessor: str = Field(pattern=r"^[a-f0-9]{64}$")
    selected: str
    excluded: str
    criterion: Literal["scalar_contrast", "declared_modifier"]
    continuity: tuple[Continuity, ...] = Field(max_length=12)
    probes: tuple[Probe, ...] = Field(max_length=6)


class ContrastRequest(_Frozen):
    """Seek comparable randomized records, without authorizing any action.

    Under stable modular mechanisms, the no-path graph rules out a mean
    change. The rival permits one but can also generate a null response.
    """

    design: Literal["independent_randomized_mean_contrast"] = (
        "independent_randomized_mean_contrast"
    )
    requires_review: Literal[True] = True
    no_path: str
    path_possible: str
    treatment: str
    outcome: str
    control: float
    intervention: float


def _full_graph(graph: Hypothesis) -> Dag:
    dag: Dag = nx.DiGraph()
    dag.add_edges_from((edge.source, edge.target) for edge in graph.edges)
    return dag


def propose_contrasts(
    plan: Investigation, guide: RevisionPlan
) -> tuple[ContrastRequest, ...]:
    """Inspect every exhausted pair of an already replayed revision."""
    if (
        plan.scales != (1,)
        or plan.modifier
        or any(v.lag for v in plan.variables)
    ):
        return ()

    x, y = plan.treatment, plan.outcome
    # Missing endpoints make a graph silent about the contrast. Never
    # remove a latent mediator before checking directed reachability.
    paths = {
        g.name: nx.has_path(_full_graph(g), x, y)
        for g in plan.graphs
        if g.status == "assumed" and {x, y} <= g.nodes
    }
    requests: list[ContrastRequest] = []
    for pair in guide.probes:
        if pair.reason != "bounded_search_exhausted":
            continue
        left, right = paths.get(pair.left), paths.get(pair.right)
        if left is None or right is None or left == right:
            continue
        requests.append(
            ContrastRequest(
                no_path=pair.right if left else pair.left,
                path_possible=pair.left if left else pair.right,
                treatment=x,
                outcome=y,
                control=plan.control,
                intervention=plan.intervention,
            )
        )
    return tuple(requests)


def _probe(left: Hypothesis, right: Hypothesis) -> Probe:
    # Keep hidden vertices in the separation calculation but never name
    # them in the proposed measurements or conditioning set.
    common = sorted(
        (left.nodes - set(left.latent)) & (right.nodes - set(right.latent))
    )
    a, b = _full_graph(left), _full_graph(right)
    for size in (0, 1):
        matches: list[Separation] = []
        for x, y in combinations(common, 2):
            for subset in combinations(
                [v for v in common if v not in (x, y)], size
            ):
                first = nx.is_d_separator(a, {x}, {y}, set(subset))
                second = nx.is_d_separator(b, {x}, {y}, set(subset))
                if first != second:
                    matches.append(
                        Separation(
                            variables=(x, y),
                            given=() if not subset else (subset[0],),
                            implied_by=left.name if first else right.name,
                        )
                    )
        # Ordering by name is reproducible but says nothing about power.
        # Finish this entire stratum before offering any recommendation.
        if len(matches) == 1:
            (only,) = matches
            return Probe(
                left=left.name,
                right=right.name,
                witness=only,
                reason="markov_implication",
            )
        if matches:
            return Probe(
                left=left.name,
                right=right.name,
                witness=None,
                reason="unranked_alternatives",
                alternatives=tuple(matches),
            )
    return Probe(
        left=left.name,
        right=right.name,
        witness=None,
        reason="no_common_pair"
        if len(common) < 2
        else "bounded_search_exhausted",
    )


def propose(
    plan: Investigation,
    parent: Report,
    digest: str,
    selected: str,
    excluded: str,
) -> RevisionPlan:
    """Compare declared structures without inspecting any new observations."""
    previous = {g.name: g for g in parent.plan.graphs}
    old: dict[tuple[str, int], tuple[int, FollowUp]] = {
        (p.graph, p.scale): (i, p.next_step)
        for i, p in enumerate(parent.dossier.proposals)
    }
    active = sorted(
        (g for g in plan.graphs if g.status == "assumed"), key=lambda g: g.name
    )
    continuity: list[Continuity] = []
    for scale in plan.scales:
        for graph in active:
            same = (
                previous.get(graph.name) == graph
                and plan.block_size == parent.plan.block_size
            )
            index, check = old[graph.name, scale] if same else (None, None)
            continuity.append(
                Continuity(
                    graph=graph.name,
                    scale=scale,
                    parent_proposal=index,
                    open_check=check,
                )
            )
    result = RevisionPlan(
        version=2,
        predecessor=digest,
        selected=selected,
        excluded=excluded,
        criterion="scalar_contrast"
        if plan.modifier is None
        else "declared_modifier",
        continuity=tuple(continuity),
        probes=tuple(_probe(a, b) for a, b in combinations(active, 2)),
    )
    if len(result.model_dump_json().encode()) > 1_048_576:
        raise ValueError("Revision plan exceeds evidence budget")
    return result
