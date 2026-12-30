"""Private comparisons with no implicit independence or causal qualification."""

from hashlib import sha256
from math import isfinite
from typing import Literal, Self

from amarth.intervention import Contract, Digest
from amarth.study import FollowUpReview
from pydantic import ConfigDict, Field, model_validator

from .revisions import Candidate, Generation

type Overlap = Literal["shared", "disjoint_declared", "unknown"]


class Evidence(Contract):
    """Reference an immutable result, its validity conditions and information roots."""

    model_config = ConfigDict(strict=True)
    artifact: Digest
    kind: Literal[
        "observation", "hypothesis", "estimate", "simulation", "counterfactual"
    ]
    outcome: Literal["reported", "negative", "abstained"]
    validity: Digest
    sources: tuple[Digest, ...] = Field(default=(), max_length=128)
    assumptions: tuple[Digest, ...] = Field(default=(), max_length=128)

    def overlap(self, other: Self) -> Overlap:
        """A missing declaration leaves dependence open, even on different runs."""
        if self.artifact == other.artifact or set(
            self.sources + self.assumptions
        ).intersection(other.sources + other.assumptions):
            return "shared"
        if not (
            self.sources
            and self.assumptions
            and other.sources
            and other.assumptions
        ):
            return "unknown"
        return "disjoint_declared"


class Comparison(Contract):
    """Preserve the autonomous record, rivals and optional replayed investigation."""

    model_config = ConfigDict(strict=True)
    autonomous: Evidence
    alternatives: tuple[Evidence, ...] = Field(max_length=32)
    investigation: Digest | None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        """Reject conflicting descriptions of the same artifact."""
        by_id: dict[str, Evidence] = {}
        for item in (self.autonomous, *self.alternatives):
            if by_id.setdefault(item.artifact, item) != item:
                raise ValueError("Inconsistent evidence")
        return self

    def information(self) -> tuple[Overlap, ...]:
        """Classify lineage overlap against the baseline without pooling estimates."""
        return tuple(
            self.autonomous.overlap(item) for item in self.alternatives
        )

    def with_review(self, review: FollowUpReview) -> Self:
        """Attach the commitment from Amarth's reauthorized review_follow_up."""
        commitment = review.report.dossier.commitment
        if self.investigation is not None and self.investigation != commitment:
            raise ValueError("Review already bound")
        return type(self)(
            autonomous=self.autonomous,
            alternatives=self.alternatives,
            investigation=commitment,
        )

    def propose(
        self,
        baseline: Generation,
        proposed: Generation,
        change: Literal["parametric", "structural"],
    ) -> Candidate:
        """Bind competing outcomes to an unqualified proposal without ranking them."""
        return Candidate(
            parent=baseline.specification,
            proposed=proposed,
            change=change,
            evidence=sha256(self.model_dump_json().encode()).hexdigest(),
        )


def residuals(
    observed: tuple[float, ...], predicted: tuple[float, ...]
) -> tuple[float, ...]:
    """Return signed errors for an already aligned, same-vintage observation roster."""
    if not 1 <= len(observed) <= 8192 or len(observed) != len(predicted):
        raise ValueError("Expected bounded aligned measurements")
    errors = tuple(y - f for y, f in zip(observed, predicted, strict=True))
    if not all(map(isfinite, errors)):
        raise ValueError("Nonfinite residual")
    return errors
