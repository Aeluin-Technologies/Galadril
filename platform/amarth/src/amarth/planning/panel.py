"""Exact shared acquisition prices for a replayed set of Markov implications."""

from dataclasses import dataclass
from typing import Literal

from amarth.inquiry import Probe, RevisionPlan, Separation
from amarth.planning.proposal import MarginalDesign, PanelBasis, bound_review
from amarth.study import FollowUpReview


@dataclass(frozen=True, slots=True)
class MarginalPower:
    """Conservative simultaneous design for measurable marginal probes.

    The family contains every possible test before choosing among panels.
    Only tests whose two endpoints are measured can actually be assessed.
    """

    family: tuple[tuple[str, str], ...]
    required: int
    missing_units: int
    critical_imbalance: int | None


@dataclass(frozen=True, slots=True)
class PanelQuote:
    """Equally priced alternatives, each covering every witnessed rival pair.

    A positive shortfall precludes funding any complete panel. The quote
    never establishes observational identifiability.
    """

    panels: tuple[tuple[str, ...], ...]
    cost: int
    shortfall: int
    requires_review: Literal[True] = True
    power: MarginalPower | None = None

    @property
    def meets_design(self) -> bool:
        """Both resource bounds hold under the stipulated marginal design."""
        return (
            self.power is not None
            and not self.power.missing_units
            and not self.shortfall
        )


@dataclass(frozen=True, slots=True, repr=False)
class PanelReview:
    """Retain unresolved rivals, original probes and independent requests."""

    follow_up: FollowUpReview
    basis: PanelBasis
    quote: PanelQuote | None


def _witnesses(probe: Probe) -> tuple[Separation, ...]:
    return (probe.witness,) if probe.witness is not None else probe.alternatives


def _ceil_ratio(numerator: int, denominator: int) -> int:
    return (numerator + denominator - 1) // denominator


def _marginal_power(
    guide: RevisionPlan, design: MarginalDesign
) -> MarginalPower:
    """Bound joint errors for disjoint pairs, with no cross-test independence."""
    family: set[tuple[str, str]] = set()
    for probe in guide.probes:
        for witness in _witnesses(probe):
            if witness.given:
                raise ValueError("Cannot power a conditional probe as marginal")
            family.add(witness.variables)

    # For N independent pairs, m tests and minimum tau d, Hoeffding bounds
    # either family error by 2m exp(-N d²/8). Replace e by 2 conservatively
    # and require N d²/8 >= ceil(log2(40m)), using only integer arithmetic.
    exponent = (40 * len(family) - 1).bit_length()
    delta = design.minimum_tau_bps
    pairs = _ceil_ratio(8 * exponent * 10_000**2, delta**2)
    required = 2 * pairs
    missing = max(0, required - design.subjects)
    # Reject at absolute concordant-minus-discordant count >= N d/2.
    critical = (
        None if missing else _ceil_ratio((design.subjects // 2) * delta, 20_000)
    )
    return MarginalPower(tuple(sorted(family)), required, missing, critical)


def _coverage(guide: RevisionPlan, bits: dict[str, int]) -> list[int]:
    """Map each of at most 4096 panels to its covered rival pairs."""
    covered = [0] * (1 << len(bits))
    for index, probe in enumerate(guide.probes):
        for witness in _witnesses(probe):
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
    power = (
        _marginal_power(guide, basis.marginal)
        if basis.marginal is not None
        else None
    )
    return PanelQuote(panels, cost, max(0, cost - basis.available), power=power)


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
