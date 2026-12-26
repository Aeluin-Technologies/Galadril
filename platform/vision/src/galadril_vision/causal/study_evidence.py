"""Bind the serialized causal report to the exact admitted observations."""

import hashlib

import orjson
from amarth.observations import ObservationWindow
from amarth.study import Report
from galadril_vision.common.exceptions import GaladrilVisionError


class CausalJobError(GaladrilVisionError):
    """Raised when a causal job fails."""


def study_identity(window: ObservationWindow) -> str:
    """Bind the cache to the admitted scalar evidence, not just to a time range."""
    digest = hashlib.sha256()
    for row in window.observations:
        digest.update(
            orjson.dumps(
                (
                    row.observation_id,
                    row.graph_node_id,
                    row.observed_at,
                    row.observation_type,
                    row.scalar_values,
                ),
                option=orjson.OPT_SORT_KEYS,
            )
        )
    return digest.hexdigest()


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
