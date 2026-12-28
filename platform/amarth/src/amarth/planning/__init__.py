"""Experimental read-only sizing for authorized Amarth investigations."""

from amarth.planning.panel import PanelReview, review_panel
from amarth.planning.power import independent_groups
from amarth.planning.proposal import (
    Basis,
    MarginalDesign,
    PanelBasis,
    Review,
    propose_budget,
)

__all__ = [
    "Basis",
    "MarginalDesign",
    "PanelBasis",
    "PanelReview",
    "Review",
    "review_budget",
    "review_panel",
]


def review_budget(
    parent_run: str,
    parent_raw: str,
    child_raw: str,
    basis: Basis,
    expected_digest: str,
) -> Review:
    """Size one shared measurement without committing to any acquisition.

    The caller must independently verify scope, live read authority and
    the registered digest before use. This result grants no permissions.
    """
    return propose_budget(
        parent_run,
        parent_raw,
        child_raw,
        basis,
        expected_digest,
        independent_groups,
    )
