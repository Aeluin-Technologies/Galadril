"""Numerical contract tests against the pinned DoWhy regressors."""

from __future__ import annotations

from collections.abc import Hashable
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace
from typing import Protocol, runtime_checkable
from unittest.mock import Mock, patch

import networkx as nx
import numpy as np
import pandas as pd
import pytest
from amarth.estimation.dowhy import DowhyEstimator
from dowhy import CausalModel


def test_identification_retains_actual_adjustment_set() -> None:
    """Distinguish a measured stratum from no adjustment or unknown evidence."""
    data = pd.DataFrame(
        {
            "pair": pd.Categorical(np.repeat(["a", "b", "c", "d"], 2)),
            "arm": [0, 1] * 4,
            "weight": [4.0, 6.1, 5.0, 6.9, 6.0, 7.8, 7.0, 9.2],
        }
    )
    graph: nx.DiGraph[Hashable] = nx.DiGraph(
        [("pair", "arm"), ("pair", "weight"), ("arm", "weight")]
    )
    result = DowhyEstimator(refutation_simulations=0).estimate_effect(
        data, graph, "arm", "weight"
    )
    assert result is not None
    assert result.ate == pytest.approx(2)
    assert result.adjustment == ("pair",)


@runtime_checkable
class _NativeRefutation(Protocol):
    @property
    def refutation_result(self) -> dict[str, object]: ...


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
    assert first.adjustment == ()
    assert repeated.ate == first.ate
    assert first.is_significant is significant
    assert repeated.is_significant is significant
    assert first.p_value is not None
    assert repeated.p_value == first.p_value
    assert first.ci_lower is None and first.ci_upper is None
    assert first.refutation is not None
    assert first.refutation.status == "not_run"
    assert not first.refutation_passed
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


def test_single_random_confounder_refit_cannot_validate_an_effect() -> None:
    """DoWhy's normal reference distribution has zero spread with one draw."""
    assert version("dowhy") == "0.14"
    treatment = np.linspace(-1.0, 1.0, 257)
    frame = pd.DataFrame(
        {"treatment": treatment, "outcome": 1.5 * treatment + treatment**2}
    )
    graph: nx.DiGraph[Hashable] = nx.DiGraph([("treatment", "outcome")])
    result = DowhyEstimator(refutation_simulations=1).estimate_effect(
        frame, graph, "treatment", "outcome"
    )
    assert result is not None
    assert result.ate == pytest.approx(1.5)
    assert result.is_significant
    assert not result.refutation_passed
    assert result.refutation is not None
    assert result.refutation.status == "indeterminate"
    assert result.refutation.p_value is None


def test_dowhy_refutes_and_bootstraps_a_bounded_scalar_fit() -> None:
    """Exercises the configured bootstrap and refutation on a known effect."""
    treatment = np.linspace(-1.0, 1.0, 257)
    frame = pd.DataFrame({"treatment": treatment, "outcome": 1.5 * treatment})
    graph: nx.DiGraph[Hashable] = nx.DiGraph([("treatment", "outcome")])
    original = CausalModel.refute_estimate
    native: list[dict[str, object]] = []

    def capture(
        model: CausalModel,
        estimand: object,
        estimate: object,
        *,
        method_name: str,
        num_simulations: int,
        random_state: np.random.RandomState,
        n_jobs: int,
    ) -> object:
        assert n_jobs == 1
        assert isinstance(random_state, np.random.RandomState)
        before = np.random.get_state()
        result = original(
            model,
            estimand,
            estimate,
            method_name=method_name,
            num_simulations=num_simulations,
            random_state=random_state,
            n_jobs=n_jobs,
        )
        np.testing.assert_equal(np.random.get_state(), before)
        expected = np.random.RandomState(0)
        for _ in range(num_simulations):
            expected.normal(size=len(frame))
        np.testing.assert_equal(random_state.get_state(), expected.get_state())
        assert isinstance(result, _NativeRefutation)
        native.append(result.refutation_result)
        return result

    with patch.object(CausalModel, "refute_estimate", new=capture):
        result = DowhyEstimator(
            refutation_simulations=2,
            confidence_interval_simulations=8,
            n_jobs=4,
        ).estimate_effect(frame, graph, "treatment", "outcome")

    assert result is not None
    assert result.refutation is not None
    assert result.refutation.method == "random_common_cause"
    [decision] = native
    probability = decision["p_value"]
    assert isinstance(probability, float)
    if np.isfinite(probability):
        assert result.refutation.p_value == probability
        assert result.refutation_passed == (
            not decision["is_statistically_significant"]
        )
    else:
        assert result.refutation.status == "indeterminate"
        assert not result.refutation_passed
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


def test_dowhy_requires_a_separate_acyclic_input_for_feedback() -> None:
    """Keep feedback intact and fit only the independently supplied DAG."""
    treatment = np.linspace(-1.0, 1.0, 30)
    frame = pd.DataFrame(
        {"treatment": treatment, "outcome": 1.5 * treatment + treatment**2 / 10}
    )
    graph: nx.DiGraph[Hashable] = nx.DiGraph()
    graph.add_edge("treatment", "outcome", weight=0.9, status="confirmed")
    graph.add_edge("outcome", "treatment", weight=0.1, status="temporal")

    estimator = DowhyEstimator(refutation_simulations=0)
    with pytest.raises(ValueError, match="without cycles"):
        estimator.estimate_effect(frame, graph, "treatment", "outcome")
    assert set(graph.edges) == {
        ("treatment", "outcome"),
        ("outcome", "treatment"),
    }

    hypothesis: nx.DiGraph[Hashable] = nx.DiGraph()
    hypothesis.add_edge("treatment", "outcome", weight=0.9, status="confirmed")
    result = estimator.estimate_effect(
        frame, hypothesis, "treatment", "outcome"
    )

    assert result is not None
    assert result.ate == pytest.approx(1.5)
    assert result.edge_status == "confirmed"
    assert graph.has_edge("outcome", "treatment")
    assert graph.edges["outcome", "treatment"]["weight"] == 0.1


@pytest.mark.parametrize(
    ("interval", "expected"),
    [
        (np.array([1.0, 2.0]), (1.0, 2.0)),
        ([1.0, 2.0], (1.0, 2.0)),
        ((1.0, 2.0), (1.0, 2.0)),
        ((2.0, 1.0), (None, None)),
        (np.array([0.0, np.nan]), (None, None)),
        (np.array([0.0, 1.0, 2.0]), (None, None)),
        ({"lower": 0.0, "upper": 1.0}, (None, None)),
    ],
)
def test_dowhy_reads_only_ordered_scalar_inference_bounds(
    interval: object, expected: tuple[float | None, float | None]
) -> None:
    """Normalizes numeric intervals and conservatively reads bootstrap p-value ranges."""
    frame = pd.DataFrame({"treatment": [1.0], "outcome": [2.0]})
    graph: nx.DiGraph[Hashable] = nx.DiGraph([("treatment", "outcome")])
    estimate = SimpleNamespace(
        value=1.5,
        test_stat_significance=Mock(return_value={"p_value": (0.01, 0.07)}),
        get_confidence_intervals=Mock(return_value=interval),
    )
    model = Mock(
        identify_effect=Mock(return_value="estimand"),
        estimate_effect=Mock(return_value=estimate),
    )
    with patch("amarth.estimation.dowhy.CausalModel", return_value=model):
        result = DowhyEstimator(
            refutation_simulations=0, confidence_interval_simulations=8
        ).estimate_effect(frame, graph, "treatment", "outcome")

    assert result is not None
    assert (result.ci_lower, result.ci_upper) == expected
    assert result.p_value == 0.07
    assert result.is_significant is False


if __name__ == "__main__":
    options = [
        __file__,
        "--import-mode=importlib",
        "--rootdir",
        str(Path(__file__).parent),
    ]
    raise SystemExit(pytest.main(options))
