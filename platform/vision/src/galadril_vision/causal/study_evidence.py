"""Bind the serialized causal report to the exact admitted observations."""

import hashlib
from dataclasses import dataclass

from amarth.inquiry import RevisionPlan
from amarth.observations import ObservationWindow
from amarth.study import (
    Investigation,
    Report,
    method_identity,
    plan_revision,
    replay_revision,
    verify_selection,
)
from galadril_ontology import GolDenied, GolEffect
from galadril_vision.common.exceptions import GaladrilVisionError


class CausalJobError(GaladrilVisionError):
    """Raised when a causal job fails."""


@dataclass(frozen=True, slots=True, repr=False)
class Predecessor:
    """Keep the original read for reauthorization alongside the document digest."""

    read: GolEffect
    run: str
    raw: str
    guide: RevisionPlan
    receipt: str

    @classmethod
    def bind(
        cls,
        read: GolEffect,
        raw: str,
        plan: Investigation,
        bucket_seconds: float,
        run: str,
    ) -> "Predecessor":
        """Check the same question after GOL admission, before any cache lookup."""
        if not read.receipt or run != plan.previous_run:
            raise GolDenied("Invalid investigation predecessor")
        try:
            guide = plan_revision(plan, bucket_seconds, raw)
        except ValueError:
            raise GolDenied("Invalid investigation predecessor") from None
        return cls(
            read=read,
            run=run,
            raw=raw,
            guide=guide,
            receipt=hashlib.sha256(read.receipt.encode()).hexdigest(),
        )


def study_summary(
    report: Report,
    plan: Investigation,
    window: ObservationWindow,
    source: str,
    parent: Predecessor | None,
) -> dict[str, object]:
    """Bind the document and its reconstructed selections to the admitted window.

    The caller owns the pre-analysis source commitment. Replaying a selection
    establishes which rows the plan requires, without certifying a mechanism.

    Raises:
        CausalJobError: The serialized document exceeds the evidence budget.
        GolDenied: The admitted request, selection or revision does not match.
    """
    document = report.model_dump_json(warnings="error")
    encoded = document.encode()
    if len(encoded) > 1_048_576:
        raise CausalJobError("Investigation exceeds evidence budget")
    try:
        checked = (
            replay_revision(parent.run, parent.raw, document)
            if parent is not None
            else Report.model_validate_json(encoded, strict=True)
        )
    except ValueError:
        raise GolDenied("Invalid investigation result") from None
    expected = parent.guide if parent else None
    if (
        checked.plan != plan
        or checked.methods != method_identity(plan)
        or checked.bucket_seconds != window.bucket.total_seconds()
        or checked.dossier.start != window.start
        or checked.dossier.end != window.end
        or checked.dossier.source != source
        or checked.dossier.revision_plan != expected
        or checked.dossier.predecessor
        != (expected.predecessor if expected else None)
    ):
        raise GolDenied("Investigation inputs changed")
    try:
        verify_selection(checked, window)
    except ValueError:
        raise GolDenied("Investigation selection changed") from None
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
