"""Validate legal propositions independently from the prose of a pleading."""

from datetime import date
from typing import Annotated, Literal

from galadril_plugins.recours_contentieux_administratif.research.piste_references import (
    OfficialVersion,
)
from pydantic import BaseModel, ConfigDict, Field

type EvidenceKey = Annotated[str, Field(pattern=r"^[MD]\d{2,3}$")]
type Statement = Annotated[str, Field(min_length=1, max_length=900)]
type Question = Annotated[str, Field(min_length=2, max_length=180)]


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
        if (
            self.on > day
            or not set(references) <= delivered
            or len(set(references)) != len(references)
        ):
            raise ValueError("Unseen, duplicate or forward-dated evidence")
        if not self.gap and (not self.support or not self.authorities):
            raise ValueError(
                "A proposition without support requires an explicit gap"
            )
        if len(set(self.authorities)) != len(self.authorities) or any(
            key not in versions or not versions[key].applies(self.on)
            for key in self.authorities
        ):
            raise ValueError("Missing or inapplicable version")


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
        if len(versions) != len(self.versions) or any(
            version.fingerprint() not in consulted for version in self.versions
        ):
            raise ValueError("Unverified official consultation")
        if not {"venue", "admissibility", "power", "merits"} <= {
            issue.topic for issue in self.issues
        }:
            raise ValueError("Missing review axis")
        for issue in self.issues:
            issue.verify(delivered, versions, day)
        if set(versions) != {
            key for issue in self.issues for key in issue.authorities
        }:
            raise ValueError("Unbound official source")

    def evidence(self) -> set[str]:
        """Count evidence once even if it supports several propositions."""
        return {
            key
            for issue in self.issues
            for key in (*issue.support, *issue.against)
        }
