"""Bind the serialized causal report to the exact admitted observations."""

import hashlib
from dataclasses import dataclass

from amarth.dossier import question_key
from amarth.study import Investigation, Report
from galadril_ontology import GolDenied, GolEffect
from galadril_vision.common.exceptions import GaladrilVisionError


class CausalJobError(GaladrilVisionError):
    """Raised when a causal job fails."""


@dataclass(frozen=True, slots=True)
class Predecessor:
    """Keep the original read for reauthorization alongside the document digest."""

    read: GolEffect
    document: str
    receipt: str

    @classmethod
    def bind(
        cls,
        read: GolEffect,
        raw: str,
        plan: Investigation,
        bucket_seconds: float,
    ) -> "Predecessor":
        """Check the same question after GOL admission, before any cache lookup."""
        encoded = raw.encode()
        if not read.receipt or len(encoded) > 1_048_576:
            raise GolDenied("Invalid investigation predecessor")
        try:
            parent = Report.model_validate_json(encoded, strict=True)
        except ValueError:
            raise GolDenied("Invalid investigation predecessor") from None
        if parent.dossier.question != question_key(plan, bucket_seconds):
            raise GolDenied("Invalid investigation predecessor")
        return cls(
            read=read,
            document=hashlib.sha256(encoded).hexdigest(),
            receipt=hashlib.sha256(read.receipt.encode()).hexdigest(),
        )


def study_summary(report: Report) -> dict[str, object]:
    """Keep hypotheses and simulations inside the signed study document."""
    document = report.model_dump_json()
    if len(document.encode()) > 1_048_576:
        raise CausalJobError("Investigation exceeds evidence budget")
    return {
        "investigation": document,
        "root_estimates": [],
        "persisted_edges": 0,
        "causal_links": 0,
        "validated_effects": 0,
        # A simulation is conditional on the study's assumptions. The report
        # carries no independent certificate validating individual mechanisms.
        "counterfactual_ready": False,
    }
