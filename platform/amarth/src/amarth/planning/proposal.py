"""Bind an independent price schedule to a replayed study transition."""

from dataclasses import dataclass
from hashlib import sha256
from operator import not_
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from amarth.dossier import Digest
from amarth.experiment import Name
from amarth.study import FollowUpReview, review_follow_up

type _Count = Annotated[int, Field(ge=0, le=2**63 - 1)]


class _Registration(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        frozen=True,
        allow_inf_nan=False,
        revalidate_instances="always",
        hide_input_in_errors=True,
    )

    def digest(self) -> str:
        """Hash the validated v1 encoding, including every resource limit."""
        checked = type(self).model_validate(self, strict=True)
        return sha256(checked.model_dump_json().encode()).hexdigest()


class Basis(_Registration):
    """External design and prices, fixed before independent acquisition.

    The protocol digest binds the environment, population, response scale,
    horizon and all assumptions of the balanced Gaussian profile. The owner
    must authenticate this declaration separately from both study documents.
    """

    profile: Literal["fixed_balanced_gaussian_v1"]
    parent_run: Digest
    parent_sha256: Digest
    child_sha256: Digest
    protocol_sha256: Digest
    minimum_difference: float = Field(gt=0)
    variance_upper_bound: float = Field(gt=0)
    fixed_cost: _Count
    unit_cost: int = Field(ge=1, le=2**63 - 1)
    accounting_unit: Name
    available: _Count
    capacity: _Count


class MarginalDesign(_Registration):
    """Fixed fresh cohort and a material absolute Kendall tau-a.

    One basis point is 1/10000. Subject order and pairing are fixed
    independently of all outcomes in the registered collection protocol.
    """

    profile: Literal["paired_concordance_v1"]
    minimum_tau_bps: int = Field(ge=1, le=10_000)
    subjects: int = Field(ge=2, le=2**63 - 1)


class PanelBasis(_Registration):
    """Quote each complete column once for a fixed independent cohort.

    The externally approved protocol binds the field meanings, population,
    sample count, collection process and analysis assumptions. Prices are
    additive whole-cohort costs in one accounting unit.
    """

    profile: Literal["fixed_observational_panel_v1"]
    parent_run: Digest
    parent_sha256: Digest
    child_sha256: Digest
    protocol_sha256: Digest
    prices: tuple[
        tuple[Name, Annotated[int, Field(ge=1, le=2**63 - 1)]], ...
    ] = Field(min_length=2, max_length=12)
    accounting_unit: Name
    available: _Count
    marginal: MarginalDesign | None = Field(default=None, exclude_if=not_)


@dataclass(frozen=True, slots=True)
class Boundary:
    """Consecutive integer arm sizes bracketing the stipulated power."""

    per_arm: int
    previous_power: float
    power: float
    provider: str
    alpha: float = 0.05
    target: float = 0.8


class PowerAnalysis(Protocol):
    """Find a proposed boundary under the fixed single-test design."""

    def __call__(self, delta: float, variance: float, /) -> Boundary: ...


@dataclass(frozen=True, slots=True)
class Quote:
    """An indivisible measurement plan. Shortages cannot change its size."""

    design: Boundary
    required: int
    cost: int
    shortfall: int
    missing_units: int
    requires_review: Literal[True] = True


@dataclass(frozen=True, slots=True, repr=False)
class Review:
    """Keep all rival names, probes, refusals and approvals in scope."""

    follow_up: FollowUpReview
    basis: Basis
    quote: Quote | None


def _fingerprint(document: str) -> str:
    if len(document) > 1_048_576:
        raise ValueError("Oversized study document")
    encoded = document.encode()
    if len(encoded) > 1_048_576:
        raise ValueError("Oversized study document")
    return sha256(encoded).hexdigest()


def bound_review(
    parent_run: str,
    parent_raw: str,
    child_raw: str,
    checked: Basis | PanelBasis,
    expected_digest: str,
) -> FollowUpReview:
    """Check a validated registration against both documents before replay."""
    if (
        checked.digest() != expected_digest
        or checked.parent_run != parent_run
        or checked.parent_sha256 != _fingerprint(parent_raw)
        or checked.child_sha256 != _fingerprint(child_raw)
    ):
        raise ValueError("Unbound planning input")
    return review_follow_up(parent_run, parent_raw, child_raw)


def propose_budget(
    parent_run: str,
    parent_raw: str,
    child_raw: str,
    basis: Basis,
    expected_digest: str,
    analysis: PowerAnalysis,
) -> Review:
    """Bind the plan before scientific work and charge one shared contrast."""
    checked = Basis.model_validate(basis, strict=True)
    review = bound_review(
        parent_run, parent_raw, child_raw, checked, expected_digest
    )
    if not review.requests:
        return Review(review, checked, None)
    if (
        len(
            {
                (r.design, r.treatment, r.outcome, r.control, r.intervention)
                for r in review.requests
            }
        )
        != 1
    ):
        raise ValueError("Multiple distinct contrasts")
    size = analysis(checked.minimum_difference, checked.variance_upper_bound)
    if (
        size.per_arm < 3
        or size.alpha != 0.05
        or size.target != 0.8
        or not 0 <= size.previous_power < size.target <= size.power <= 1
    ):
        raise ValueError("Unverified integer power boundary")
    total = 2 * size.per_arm
    cost = checked.fixed_cost + total * checked.unit_cost
    if cost > 2**63 - 1:
        raise ValueError("Cost exceeds accounting range")
    quote = Quote(
        size,
        total,
        cost,
        max(0, cost - checked.available),
        max(0, total - checked.capacity),
    )
    return Review(review, checked, quote)
