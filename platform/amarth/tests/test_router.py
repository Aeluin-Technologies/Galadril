"""Tests for persistable causal-link enrichment."""

from __future__ import annotations

from collections.abc import Hashable
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, patch

import networkx as nx
import pytest
from amarth.observations import Observation, ObservationWindow, WindowEvidence
from amarth.router import AmarthRouter


def _window(scope: str) -> ObservationWindow:
    """Gives repeated observations consistent, scope-specific ESKG provenance."""
    start = datetime(2026, 8, 24, tzinfo=UTC)
    observations = tuple(
        observation
        for offset in range(30)
        for observation in (
            Observation(
                observation_id=f"{scope}:face:{offset}",
                graph_node_id=f"{scope}:vision-event",
                observed_at=start + timedelta(seconds=offset),
                observation_type="FacialExpressionShift",
                scalar_values={"confidence": offset / 30.0},
            ),
            Observation(
                observation_id=f"{scope}:text:{offset}",
                graph_node_id=f"{scope}:text-state",
                observed_at=start + timedelta(seconds=offset),
                observation_type="TextSentimentChange",
                scalar_values={"sentiment": offset / 60.0},
            ),
        )
    )
    return ObservationWindow(
        start=start,
        end=start + timedelta(seconds=29),
        bucket=timedelta(seconds=1),
        observations=observations,
    )


@pytest.mark.parametrize(
    ("supported", "lag", "p", "q"),
    [
        (True, 1, 0.8, 0.01),
        (True, 1, 0.01, None),
        (True, 1, None, 0.02),
        (True, None, 0.01, 0.02),
        (True, 0, 0.01, 0.02),
        (False, 1, None, None),
    ],
)
def test_inconsistent_window_statistics_are_refused(
    supported: bool, lag: int | None, p: float | None, q: float | None
) -> None:
    """Raw and BH-adjusted tests must describe one supported positive lag."""
    start = datetime(2026, 8, 24, tzinfo=UTC)
    with pytest.raises(ValueError):
        WindowEvidence(
            first_sample=start,
            last_sample=start + timedelta(seconds=29),
            samples=30,
            supported=supported,
            lag_steps=lag,
            p_value=p,
            q_value=q,
        )


def test_causal_link_contains_lag_confidence_and_eskg_provenance() -> None:
    """Converts lagged links without carrying provenance across evidence windows."""
    graph: nx.DiGraph[Hashable] = nx.DiGraph()
    graph.add_edge(
        "FacialExpressionShift.confidence",
        "TextSentimentChange.sentiment",
        confidence_score=0.87,
        effect_size=0.62,
        optimal_lag=3,
        p_value=0.01,
        q_value=0.02,
        stability=1.0,
        method="tigramite.pcmci",
    )
    router = AmarthRouter()
    with (
        patch("amarth.router.discover_graph", return_value=graph),
        patch(
            "amarth.router.DowhyEstimator",
            return_value=Mock(estimate_effect=Mock(return_value=None)),
        ),
    ):
        for scope in ("first", "second"):
            result = router.analyze_observation_window(
                _window(scope), "TextSentimentChange.sentiment"
            )

            [link] = result["causal_links"]
            assert link.confidence_score == link.stability == 1.0
            assert link.score_kind == "window_support_fraction"
            assert link.p_value == 0.01
            assert link.q_value == 0.02
            assert link.time_lag_seconds == 3.0
            with pytest.raises(ValueError, match="lag"):
                type(link).model_validate({**link.model_dump(), "lag_steps": 1})
            assert link.source_node_ids == (f"{scope}:vision-event",)
            assert link.target_node_ids == (f"{scope}:text-state",)
            assert link.supports_counterfactual is False
            assert result["metadata"]["counterfactual_ready"] is False


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
