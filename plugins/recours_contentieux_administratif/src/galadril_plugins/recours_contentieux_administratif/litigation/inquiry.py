"""Validate legal propositions independently from the prose of a pleading."""

import re
from datetime import date
from typing import Annotated, Literal

from galadril_plugins.recours_contentieux_administratif.research.piste_references import (
    OfficialVersion,
)
from pydantic import BaseModel, ConfigDict, Field

type EvidenceKey = Annotated[str, Field(pattern=r"^[MD]\d{2,3}$")]
type Statement = Annotated[str, Field(min_length=1, max_length=900)]
type Question = Annotated[str, Field(min_length=2, max_length=180)]


type Rejection = Literal[
    "future_assessment",
    "evidence_not_delivered",
    "duplicate_evidence",
    "unmarked_gap",
    "duplicate_authority",
    "unknown_version",
    "inapplicable_version",
    "duplicate_version",
    "missing_consultation",
    "invalid_receipt",
    "missing_axis",
    "unbound_source",
    "missing_original",
    "ambiguous_original",
    "stale_scope",
    "no_verified_basis",
]


class PreparationRejected(ValueError):
    """Report only a closed code. Never propagate proposal text into telemetry."""

    def __init__(self, reason: Rejection) -> None:
        self.reason = reason
        super().__init__(reason)


class AnalysisRecord(BaseModel):
    """Restrict the working record to finite, reviewed members."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        hide_input_in_errors=True,
        str_strip_whitespace=True,
    )


class Issue(AnalysisRecord):
    """One proposition, its predicates, competing evidence and residual uncertainty."""

    topic: Literal[
        "venue", "admissibility", "power", "procedure", "merits", "relief"
    ]
    rule: Statement
    conditions: Statement
    on: date
    support: list[EvidenceKey] = Field(max_length=12)
    against: list[EvidenceKey] = Field(max_length=12)
    objection: Statement
    gap: str = Field(max_length=512)
    authorities: list[str] = Field(max_length=6)

    def verify(
        self,
        delivered: set[str],
        versions: dict[str, OfficialVersion],
        day: date,
    ) -> None:
        """Check evidence membership separately from temporal applicability."""
        references = self.support + self.against
        if self.on > day:
            raise PreparationRejected("future_assessment")
        if not set(references) <= delivered:
            raise PreparationRejected("evidence_not_delivered")
        if len(set(references)) != len(references):
            raise PreparationRejected("duplicate_evidence")
        if not self.gap and (not self.support or not self.authorities):
            raise PreparationRejected("unmarked_gap")
        if len(set(self.authorities)) != len(self.authorities):
            raise PreparationRejected("duplicate_authority")
        for key in self.authorities:
            if key not in versions:
                raise PreparationRejected("unknown_version")
            if not versions[key].applies(self.on):
                raise PreparationRejected("inapplicable_version")


class Inquiry(AnalysisRecord):
    """Research can retain open questions. Filing cannot silently promote them."""

    issues: list[Issue] = Field(min_length=4, max_length=10)
    versions: list[OfficialVersion] = Field(max_length=10)
    questions: list[Question] = Field(default_factory=list, max_length=12)

    def validate_record(
        self, delivered: set[str], consulted: dict[str, str], day: date
    ) -> None:
        """Require complete review axes and scope-bound independent lookup receipts."""
        versions = {row.identifier: row for row in self.versions}
        if len(versions) != len(self.versions):
            raise PreparationRejected("duplicate_version")
        for version in self.versions:
            receipt = consulted.get(version.fingerprint())
            if receipt is None:
                raise PreparationRejected("missing_consultation")
            if not re.fullmatch(r"[a-f0-9]{64}", receipt):
                raise PreparationRejected("invalid_receipt")
        if not {"venue", "admissibility", "power", "merits"} <= {
            issue.topic for issue in self.issues
        }:
            raise PreparationRejected("missing_axis")
        for issue in self.issues:
            issue.verify(delivered, versions, day)
        if set(versions) != {
            key for issue in self.issues for key in issue.authorities
        }:
            raise PreparationRejected("unbound_source")

    def evidence(self) -> set[str]:
        """Count evidence once even if it supports several propositions."""
        return {
            key
            for issue in self.issues
            for key in (*issue.support, *issue.against)
        }
