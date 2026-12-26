"""Directional sensitivity analysis for the two reviewed LI journal cuts.

The host holds an exclusive grant across the study. Its check receives
only the input cut and its original bytes, never outcomes or estimates.
This finite profile has no writer, identity resolver or production routing.
"""

from collections.abc import Callable, Hashable
from dataclasses import dataclass, field
from hashlib import sha256
from importlib.metadata import version
from math import fsum, isclose
from typing import Annotated, Literal

import networkx as nx
import pandas as pd
from amarth import DowhyEstimator
from amarth.experiment import Edge, Hypothesis, Method
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

_GRAPH = Hypothesis(
    name="closed_assignment",
    edges=(Edge(source="exposure", target="response"),),
    assumptions=(
        "consistency",
        "positivity",
        "independent_randomization",
        "no_interference",
        "complete_registration",
        "outcome_blind_linkage",
    ),
)
_METHOD = Method(
    name="amarth.identity_sensitivity",
    version="1",
    capabilities=("conditional_average_effect", "between_assignment_variance"),
    assumptions=_GRAPH.assumptions,
    requirements=(
        "fixed roster of 18",
        "all three exact assignments",
        "no feedback",
    ),
    identification="DoWhy 0.14 backdoor, empty adjustment under the assumed DAG",
    estimation="DoWhy 0.14 backdoor.linear_regression, one versus zero",
    evaluation=(
        "check every branch against cell means",
        "no pooled significance",
    ),
    minimum_samples=18,
)
# Both complete pair rosters have the same energy divisor. A selector-dependent
# denominator in the sparse v1 profile precludes its general use here.
_CUTS = {
    1: "f0b0507cdb295f90bcbdc42bbbe1966b9fa9aa29fef229d0bb8594a53c9c3793",
    2: "6f3a178293ba802292f1162ae06881f3cfdc39fb48dcc861a98c50d297b89ec3",
}
type Grant = Callable[[int, bytes], bool]


class World(BaseModel):
    """One canonical alternative with positive conditional weight."""

    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, hide_input_in_errors=True
    )
    labels: tuple[int, int, int]
    probability: Annotated[FiniteFloat, Field(gt=0, le=1)]


def validate(worlds: tuple[World, ...]) -> tuple[World, ...]:
    """Admit exactly the closed support in role order, regardless of score order."""
    ordered = tuple(sorted(worlds, key=lambda w: w.labels))
    if tuple(w.labels for w in ordered) != ((0, 1, 0), (0, 1, 1), (0, 1, 2)):
        raise ValueError("Incomplete or ambiguous identity support")
    if not isclose(
        fsum(w.probability for w in ordered), 1, abs_tol=1e-12, rel_tol=0
    ):
        raise ValueError("Incomplete identity mass")
    return ordered


class _Projection(BaseModel):
    """Read only the fields used for computation after whole-archive review.

    The grant and immutable pins bind every byte, including the omitted
    metadata. Keep the entire original export alongside the projection.
    """

    model_config = ConfigDict(
        strict=True, frozen=True, hide_input_in_errors=True, extra="ignore"
    )
    status: Literal["Exact"]
    decision: Literal["Hypothesis"]
    omitted_mass_bound: FiniteFloat
    valid_from: int
    valid_until: int
    candidates: tuple[tuple[int, int], ...]
    partitions: tuple[World, ...]


class _Export(BaseModel):
    model_config = ConfigDict(
        strict=True, frozen=True, hide_input_in_errors=True, extra="forbid"
    )
    profile: Literal["li/identity-proposal/v1"]
    revision: int
    proposal: _Projection


class ConditionalEffect(BaseModel):
    """Snapshot of the branch-local diagnostics before the provider returns."""

    model_config = ConfigDict(
        frozen=True, strict=True, hide_input_in_errors=True
    )
    treatment: Literal["exposure"]
    outcome: Literal["response"]
    method_name: Literal["backdoor.linear_regression"]
    ate: FiniteFloat
    adjustment: tuple[()]
    stderr: Annotated[FiniteFloat, Field(ge=0)] | None
    p_value: Annotated[FiniteFloat, Field(ge=0, le=1)] | None


@dataclass(frozen=True, slots=True, repr=False)
class Branch:
    """One provider result, retaining its local diagnostics and adjustment."""

    world: World
    effect: ConditionalEffect


@dataclass(frozen=True, slots=True, repr=False)
class Sensitivity:
    """One conditional comparison on a shared population and evidence lineage.

    The archive carries the exact provenance, constraints, factor and predecessor.
    A later grant is required for any further use. No combined confidence
    statement or independent evidence about the linkage is produced.
    """

    revision: int
    archive: bytes
    outcomes: tuple[int, ...]
    branches: tuple[Branch, ...]
    graph: Hypothesis = field(default=_GRAPH, init=False)
    method: Method = field(default=_METHOD, init=False)
    independent_linkage_evidence: Literal[False] = field(
        default=False, init=False
    )

    @property
    def mean(self) -> float:
        """Average over complete assignments, with no outcome-based update."""
        return fsum(b.world.probability * b.effect.ate for b in self.branches)

    @property
    def between_variance(self) -> float:
        """Measure assignment sensitivity only, excluding sampling variability."""
        mean = self.mean
        return fsum(
            b.world.probability * (b.effect.ate - mean) ** 2
            for b in self.branches
        )


def _branch(
    world: World, outcomes: tuple[int, ...], estimator: DowhyEstimator
) -> Branch:
    _, _, assigned = world.labels
    exposure = (0, 0, 1, 1) * 4 + (int(assigned == 0), int(assigned == 1))
    frame = pd.DataFrame({"exposure": exposure, "response": outcomes})
    graph: nx.DiGraph[Hashable] = nx.DiGraph(
        [(edge.source, edge.target) for edge in _GRAPH.edges]
    )
    result = estimator.estimate_effect(frame, graph, "exposure", "response")
    if result is None or result.adjustment != ():
        raise ValueError("Unidentified or unexpected adjustment")
    treated = sum(exposure)
    successes = sum(x * y for x, y in zip(exposure, outcomes, strict=True))
    reference = successes / treated - (sum(outcomes) - successes) / (
        len(outcomes) - treated
    )
    if not isclose(result.ate, reference, abs_tol=1e-10, rel_tol=0):
        raise ValueError("Provider disagrees with the closed design")
    effect = ConditionalEffect.model_validate(result, from_attributes=True)
    return Branch(world, effect)


def contrast(
    raw: bytes, revision: int, approved: Grant, *, complement: bool = False
) -> Sensitivity:
    """Replay the synthetic contrast within one host-held authorization scope.

    Raise PermissionError on missing authority or a mismatched journal cut.
    Raise ValueError on an unsupported method, law or provider response.
    Fail the entire run if any positive-mass branch cannot be evaluated.
    """
    if (
        type(revision) is not int
        or type(raw) is not bytes
        or len(raw) > 8192
        or revision not in _CUTS
        or approved(revision, raw) is not True
        or sha256(raw).hexdigest() != _CUTS[revision]
    ):
        raise PermissionError("Study unavailable")
    exported = _Export.model_validate_json(raw)
    p = exported.proposal
    if (
        exported.revision != revision
        or p.omitted_mass_bound != 0
        or (p.valid_from, p.valid_until) != (10, 70)
        or p.candidates != ((0, 1), (0, 2), (1, 2))
        or version("dowhy") != "0.14"
    ):
        raise ValueError("Unsupported identity study")
    worlds = validate(p.partitions)
    outcomes: tuple[int, ...] = (0, 1, 0, 1) * 4 + (1, 0)
    if complement:
        outcomes = tuple(1 - y for y in outcomes)
    estimator = DowhyEstimator(refutation_simulations=0)
    branches = tuple(_branch(w, outcomes, estimator) for w in worlds)
    study = Sensitivity(revision, raw, outcomes, branches)
    if approved(revision, raw) is not True:
        raise PermissionError("Study unavailable")
    return study
