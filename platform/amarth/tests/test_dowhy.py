"""Numerical contract tests against the pinned DoWhy regressors."""

from __future__ import annotations

from collections.abc import Hashable
from pathlib import Path

import networkx as nx
import numpy as np
import pandas as pd
import pytest
from amarth.estimation.dowhy import DowhyEstimator


@pytest.mark.parametrize(("slope", "significant"), [(1.5, True), (0.0, False)])
def test_dowhy_replays_one_scalar_estimand(
    slope: float, significant: bool
) -> None:
    """Distinguishes a deterministic signal from an orthogonal null outcome."""
    treatment = np.linspace(-1.0, 1.0, 257)
    frame = pd.DataFrame(
        {"treatment": treatment, "outcome": slope * treatment + treatment**2}
    )
    graph: nx.DiGraph[Hashable] = nx.DiGraph([("treatment", "outcome")])
    estimator = DowhyEstimator(refutation_simulations=0)
    original = frame.copy()

    first = estimator.estimate_effect(frame, graph, "treatment", "outcome")
    repeated = estimator.estimate_effect(frame, graph, "treatment", "outcome")

    assert first is not None
    assert repeated is not None
    assert first.ate == pytest.approx(slope, abs=1e-10)
    assert repeated.ate == first.ate
    assert first.is_significant is significant
    assert repeated.is_significant is significant
    assert first.p_value is not None
    assert repeated.p_value == first.p_value
    assert first.ci_lower is None and first.ci_upper is None
    assert list(graph.edges) == [("treatment", "outcome")]
    pd.testing.assert_frame_equal(frame, original)


def test_dowhy_returns_no_estimate_when_target_is_absent() -> None:
    """Treats an absent graph target as absence of a causal path."""
    graph: nx.DiGraph[Hashable] = nx.DiGraph()
    graph.add_node("treatment")
    frame = pd.DataFrame({"treatment": [1.0], "outcome": [2.0]})

    result = DowhyEstimator().estimate_effect(
        frame, graph, "treatment", "outcome"
    )

    assert result is None


def test_dowhy_refutes_and_bootstraps_a_bounded_scalar_fit() -> None:
    """Exercises the configured bootstrap and refutation on a known effect."""
    treatment = np.linspace(-1.0, 1.0, 257)
    frame = pd.DataFrame({"treatment": treatment, "outcome": 1.5 * treatment})
    graph: nx.DiGraph[Hashable] = nx.DiGraph([("treatment", "outcome")])
    result = DowhyEstimator(
        refutation_simulations=2, confidence_interval_simulations=8
    ).estimate_effect(frame, graph, "treatment", "outcome")

    assert result is not None
    assert result.refutation_passed is True
    assert (result.ci_lower, result.ci_upper) == pytest.approx(
        (1.5, 1.5), abs=1e-10
    )


def test_dowhy_returns_no_estimate_for_unobserved_confounding() -> None:
    """Keeps DoWhy's unidentifiable backdoor effect out of the result contract."""
    treatment = np.linspace(-1.0, 1.0, 30)
    frame = pd.DataFrame({"treatment": treatment, "outcome": 1.5 * treatment})
    graph: nx.DiGraph[Hashable] = nx.DiGraph(
        [
            ("hidden", "treatment"),
            ("hidden", "outcome"),
            ("treatment", "outcome"),
        ]
    )

    assert (
        DowhyEstimator().estimate_effect(frame, graph, "treatment", "outcome")
        is None
    )


if __name__ == "__main__":
    options = [
        __file__,
        "--import-mode=importlib",
        "--rootdir",
        str(Path(__file__).parent),
    ]
    raise SystemExit(pytest.main(options))
