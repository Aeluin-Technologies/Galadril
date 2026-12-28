"""Exact shared acquisition prices for a replayed set of Markov implications."""

from dataclasses import dataclass
from typing import Literal

from amarth.inquiry import RevisionPlan
from amarth.planning.proposal import PanelBasis, bound_review
from amarth.study import FollowUpReview


@dataclass(frozen=True, slots=True)
class PanelQuote:
    """Equally priced alternatives, each covering every witnessed rival pair.

    A positive shortfall precludes funding any complete panel. The quote
    establishes neither power nor observational identifiability.
    """

    panels: tuple[tuple[str, ...], ...]
    cost: int
    shortfall: int
    requires_review: Literal[True] = True


@dataclass(frozen=True, slots=True, repr=False)
class PanelReview:
    """Retain unresolved rivals, original probes and independent requests."""

    follow_up: FollowUpReview
    basis: PanelBasis
    quote: PanelQuote | None


def _coverage(guide: RevisionPlan, bits: dict[str, int]) -> list[int]:
    """Map each of at most 4096 panels to its covered rival pairs."""
    covered = [0] * (1 << len(bits))
    for index, probe in enumerate(guide.probes):
        witnesses = (
            (probe.witness,)
            if probe.witness is not None
            else probe.alternatives
        )
        for witness in witnesses:
            names = (*witness.variables, *witness.given)
            covered[sum(bits[name] for name in names)] |= 1 << index

    # A panel inherits every witness whose required fields are a subset.
    # This closure avoids taking a Cartesian product of tied witnesses.
    for bit in bits.values():
        for mask in range(len(covered)):
            if mask & bit:
                covered[mask] |= covered[mask ^ bit]
    return covered


def _quote(guide: RevisionPlan, basis: PanelBasis) -> PanelQuote | None:
    prices = dict(basis.prices)
    bits = {name: 1 << i for i, name in enumerate(sorted(prices))}
    covered = _coverage(guide, bits)
    required = covered[-1]
    if not required:
        return None

    costs: dict[tuple[str, ...], int] = {}
    for mask, pairs in enumerate(covered):
        if pairs == required:
            panel = tuple(name for name, bit in bits.items() if mask & bit)
            costs[panel] = sum(prices[name] for name in panel)
    cost = min(costs.values())
    if cost > 2**63 - 1:
        raise ValueError("Cost exceeds accounting range")
    panels = tuple(sorted(p for p, amount in costs.items() if amount == cost))
    return PanelQuote(panels, cost, max(0, cost - basis.available))


def review_panel(
    parent_run: str,
    parent_raw: str,
    child_raw: str,
    basis: PanelBasis,
    expected_digest: str,
) -> PanelReview:
    """Price complete panels for fresh simultaneous observational units.

    Authenticate both reads and the expected digest independently. Recheck
    applicability, authority, power and multiplicity before any acquisition.
    This proposal grants no permission. A rival permitting dependence can
    still generate independence. Exhausted pairs remain unresolved.

    Raises:
        ValueError: Invalid binding, unsupported profile or unpriceable panel.
    """
    checked = PanelBasis.model_validate(basis, strict=True)
    review = bound_review(
        parent_run, parent_raw, child_raw, checked, expected_digest
    )
    plan = review.report.plan
    guide = review.report.dossier.revision_plan
    if (
        guide is None
        or plan.scales != (1,)
        or any(v.lag for v in plan.variables)
    ):
        raise ValueError("Unsupported observational panel")
    prices = dict(checked.prices)
    if len(prices) != len(checked.prices) or prices.keys() != {
        v.name for v in plan.variables
    }:
        raise ValueError("Expected one price per observed variable")
    return PanelReview(review, checked, _quote(guide, checked))
