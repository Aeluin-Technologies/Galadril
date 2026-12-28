"""Bind the serialized causal report to the exact admitted observations."""

import hashlib
from dataclasses import dataclass

from amarth.dossier import question_key
from amarth.observations import ObservationWindow
from amarth.study import Investigation, Report, method_identity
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
        if parent.dossier.question != question_key(
            plan, bucket_seconds
        ) or parent.methods != method_identity(parent.plan):
            raise GolDenied("Invalid investigation predecessor")
        return cls(
            read=read,
            document=hashlib.sha256(encoded).hexdigest(),
            receipt=hashlib.sha256(read.receipt.encode()).hexdigest(),
        )


def study_summary(
    report: Report,
    plan: Investigation,
    window: ObservationWindow,
    source: str,
    predecessor: str | None,
) -> dict[str, object]:
    """Validate the actual bytes to sign against the request pinned before analysis."""
    document = report.model_dump_json(warnings="error")
    encoded = document.encode()
    if len(encoded) > 1_048_576:
        raise CausalJobError("Investigation exceeds evidence budget")
    try:
        checked = Report.model_validate_json(encoded, strict=True)
    except ValueError:
        raise GolDenied("Invalid investigation result") from None
    if (
        checked.plan != plan
        or checked.methods != method_identity(plan)
        or checked.bucket_seconds != window.bucket.total_seconds()
        or checked.dossier.start != window.start
        or checked.dossier.end != window.end
        or checked.dossier.source != source
        or checked.dossier.predecessor != predecessor
    ):
        raise GolDenied("Investigation inputs changed")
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
