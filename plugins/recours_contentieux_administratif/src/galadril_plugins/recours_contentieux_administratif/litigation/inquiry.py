"""Validate legal propositions independently from the prose of a pleading."""

import re
from datetime import date
from typing import Annotated, Literal

from galadril_plugins.recours_contentieux_administratif.research.piste_references import (
    OfficialVersion,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError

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
    both: list[EvidenceKey] = Field(default_factory=list, max_length=12)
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
        references = self.support + self.against + self.both
        if self.on > day:
            raise PreparationRejected("future_assessment")
        if not set(references) <= delivered:
            raise PreparationRejected("evidence_not_delivered")
        if len(set(references)) != len(references):
            raise PreparationRejected("duplicate_evidence")
        if not self.gap and (
            not (self.support or self.both) or not self.authorities
        ):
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
    versions: list[OfficialVersion] = Field(default_factory=list, max_length=10)
    questions: list[Question] = Field(default_factory=list, max_length=12)

    @classmethod
    def parse_response(cls, text: str) -> "Inquiry":
        """Describe schema failures without reflecting keys, values or free-form messages."""
        try:
            return cls.model_validate_json(text)
        except ValidationError as error:
            codes: set[str] = set()
            known = (
                set(cls.model_fields)
                | set(Issue.model_fields)
                | set(OfficialVersion.model_fields)
            )
            for problem in error.errors(
                include_input=False, include_context=False, include_url=False
            ):
                path = ".".join(
                    key
                    for key in problem["loc"]
                    if isinstance(key, str) and key in known
                )
                codes.add((path or "root") + ":" + problem["type"])
            raise ValueError(",".join(sorted(codes)[:12])) from None

    def bind_consultations(self, sources: list[OfficialVersion]) -> "Inquiry":
        """Resolve suggestions against official records. Unconfirmed leads stay open."""
        available: dict[str, OfficialVersion] = {}
        for source in sources:
            if source != available.setdefault(source.identifier, source):
                raise PreparationRejected("duplicate_version")
        used: dict[str, OfficialVersion] = {}
        issues: list[Issue] = []
        for issue in self.issues:
            keys: list[str] = []
            for key in issue.authorities:
                source = available.get(key)
                if source is not None and source.applies(issue.on):
                    keys.append(key)
                    used[key] = source
            gap = issue.gap
            if len(keys) != len(issue.authorities) and not gap:
                gap = "Fondement à vérifier dans une version officielle applicable."
            supporting = dict.fromkeys(issue.support)
            contrary = dict.fromkeys(issue.against)
            shared = dict.fromkeys(
                [*issue.both, *(ref for ref in supporting if ref in contrary)]
            )
            issues.append(
                Issue.model_validate(
                    {
                        **issue.model_dump(),
                        "authorities": list(dict.fromkeys(keys)),
                        "gap": gap,
                        "support": [
                            ref for ref in supporting if ref not in shared
                        ],
                        "against": [
                            ref for ref in contrary if ref not in shared
                        ],
                        "both": list(shared),
                    }
                )
            )
        return Inquiry(
            issues=issues,
            versions=list(used.values()),
            questions=self.questions,
        )

    def defer_unseen(self, delivered: set[str]) -> "Inquiry":
        """Keep unresolved pointers as lookup requests only, never as evidence links."""
        issues: list[Issue] = []
        for issue in self.issues:
            missing = (
                set(issue.support + issue.against + issue.both) - delivered
            )
            if not missing:
                issues.append(issue)
                continue
            gap = (
                "À rechercher avant toute utilisation : "
                + ", ".join(sorted(missing))
                + "."
            )
            if issue.gap:
                gap += " " + issue.gap
            issues.append(
                Issue.model_validate(
                    {
                        **issue.model_dump(),
                        "gap": gap,
                        "support": [
                            item for item in issue.support if item in delivered
                        ],
                        "against": [
                            item for item in issue.against if item in delivered
                        ],
                        "both": [
                            item for item in issue.both if item in delivered
                        ],
                    }
                )
            )
        return self.model_copy(update={"issues": issues})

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
            for key in (*issue.support, *issue.against, *issue.both)
        }
