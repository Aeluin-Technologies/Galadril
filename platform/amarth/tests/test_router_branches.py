"""Branch-focused tests for causal analysis orchestration."""

from __future__ import annotations

from collections.abc import Hashable, Iterator
from datetime import UTC, datetime, timedelta, timezone
from typing import TypedDict
from unittest.mock import Mock, patch

import networkx as nx
import numpy as np
import pandas as pd
import pytest
from amarth import Observation, ObservationWindow
from amarth.estimation.dowhy import CausalEstimateResult
from amarth.router import AmarthRouter
from tigramite import data_processing as pp
from tigramite.independence_tests.parcorr import ParCorr
from tigramite.pcmci import PCMCI


class _RouterBounds(TypedDict, total=False):
    max_pcmci_variables: int
    max_analysis_windows: int


def _effect(
    treatment: str, outcome: str, *, accepted: bool
) -> CausalEstimateResult:
    return CausalEstimateResult(
        treatment=treatment,
        outcome=outcome,
        ate=0.5,
        edge_status="confirmed",
        is_significant=True,
        refutation_passed=accepted,
        method_name="fixture",
        summary="typed effect fixture",
        p_value=0.05,
        stderr=None,
        ci_lower=None,
        ci_upper=None,
    )


def _estimator(effect: CausalEstimateResult | None = None) -> Mock:
    return Mock(estimate_effect=Mock(return_value=effect))


def _time_frame(rows: int, *features: str) -> pd.DataFrame:
    """Builds one reproducible temporal fixture with independently named columns."""
    return pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=rows, freq="1min"),
            **{feature: np.arange(rows, dtype=float) for feature in features},
        }
    )


def test_analyze_observation_window_delegates_prepared_contract() -> None:
    """Passes aligned ESKG features and provenance to the shared analyzer."""
    start = datetime(2026, 8, 24, tzinfo=UTC)
    window = ObservationWindow(
        start=start,
        end=start + timedelta(seconds=1),
        bucket=timedelta(seconds=1),
        observations=(
            Observation(
                observation_id="one",
                graph_node_id="node-one",
                observed_at=start,
                observation_type="Signal",
                scalar_values={"value": 1.0},
            ),
        ),
    )
    result = AmarthRouter().analyze_observation_window(
        window, "Signal.value", analysis_window_size="2s"
    )

    assert result["analysis_frame"]["timestamp"].to_list() == [
        start,
        start + timedelta(seconds=1),
    ]
    assert result["metadata"]["inferred_params"]["window_size"] == "2s"
    assert result["metadata"]["sampling_interval_seconds"] == 1.0


def test_analyze_static_data_returns_complete_metadata() -> None:
    """Runs the static path and preserves legacy single-embedding input."""
    frame = pd.DataFrame(
        {
            "embedding": [[0.1, 0.2], [0.2, 0.3], [0.3, 0.4]],
            "outcome": [1.0, 2.0, 3.0],
        }
    )
    prior: nx.DiGraph[Hashable] = nx.DiGraph([("embedding.pc0", "outcome")])
    effect = _effect("embedding.pc0", "outcome", accepted=True)
    with patch("amarth.router.DowhyEstimator", return_value=_estimator(effect)):
        result = AmarthRouter().analyze(
            frame,
            "outcome",
            embedding_col="embedding",
            prior_graph=prior,
            sampling_interval_seconds=2.0,
        )

    assert result["causal_effects"] == [effect]
    assert result["metadata"]["counterfactual_ready"] is False
    [link] = result["causal_links"]
    assert link.supports_counterfactual is False
    assert result["metadata"]["is_temporal"] is False
    assert result["metadata"]["used_embeddings"] is True
    assert result["metadata"]["sampling_interval_seconds"] == 2.0
    assert "embedding.pc0" in result["analysis_frame"]


def test_analyze_temporal_data_aligns_and_infers_interval() -> None:
    """Runs temporal discovery and converts lag steps into elapsed seconds."""
    frame = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=12, freq="3s"),
            "cause": np.arange(12, dtype=float),
            "outcome": np.arange(12, dtype=float) * 2.0,
        }
    )
    dag: nx.DiGraph[str] = nx.DiGraph()
    dag.add_edge(
        "cause",
        "outcome",
        optimal_lag=2,
        confidence_score=0.8,
        effect_size=0.5,
    )
    router = AmarthRouter()
    with (
        patch.object(
            router, "_windowed_temporal_discovery", return_value=(dag, 1)
        ),
        patch.object(router, "_estimate_effects", return_value=[]),
    ):
        result = router.analyze(frame, "outcome", time_col="timestamp")

    assert result["metadata"]["is_temporal"] is True
    assert result["metadata"]["samples_processed"] == 12
    assert result["metadata"]["sampling_interval_seconds"] == 3.0
    assert result["causal_links"][0].time_lag_seconds == 6.0


def test_temporal_alignment_uses_chronological_order_without_mutating_input() -> (
    None
):
    """Keep the original observations in timestamp order without lag imputation."""
    frame = pd.DataFrame(
        {
            "timestamp": [
                "2026-01-03T00:00:00Z",
                "2026-01-01T00:00:00Z",
                "2026-01-02T00:00:00Z",
            ],
            "cause": [30.0, 10.0, 20.0],
            "outcome": [300.0, 100.0, 200.0],
        }
    )
    dag: nx.DiGraph[Hashable] = nx.DiGraph()
    dag.add_edge("cause", "outcome", optimal_lag=1)
    router = AmarthRouter()
    with (
        patch.object(
            router, "_windowed_temporal_discovery", return_value=(dag, 1)
        ),
        patch.object(router, "_estimate_effects") as estimator,
    ):
        result = router.analyze(frame, "outcome", time_col="timestamp")

    estimator.assert_not_called()
    assert result["analysis_frame"]["outcome"].to_list() == [
        100.0,
        200.0,
        300.0,
    ]
    assert result["analysis_frame"]["cause"].to_list() == [10.0, 20.0, 30.0]
    assert frame["cause"].to_list() == [30.0, 10.0, 20.0]


def test_projection_rejects_an_existing_scalar_feature_name() -> None:
    """Protects a scalar input from replacement by a projected component."""
    frame = pd.DataFrame(
        {
            "embedding": [[1.0], [2.0]],
            "embedding.pc0": [10.0, 20.0],
            "outcome": [0.0, 1.0],
        }
    )
    with pytest.raises(
        ValueError, match="embedding components overlap existing columns"
    ):
        AmarthRouter().analyze(
            frame,
            "outcome",
            embedding_col="embedding",
            prior_graph=nx.DiGraph(),
        )


@pytest.mark.parametrize(
    "dense_values",
    [([[], []]), ([[float("inf")], [1.0]]), ([[[1.0]], [[2.0]]])],
    ids=["empty-vectors", "nonfinite-vectors", "nested-vectors"],
)
def test_router_rejects_malformed_dense_values(
    dense_values: list[object],
) -> None:
    """Rejects invalid numeric embeddings before untrusted data reach PCMCI."""
    frame = pd.DataFrame({"embedding": dense_values, "outcome": [1.0, 2.0]})
    with pytest.raises(
        ValueError, match="embedding.*finite vectors of equal width"
    ):
        AmarthRouter().analyze(
            frame,
            "outcome",
            embedding_col="embedding",
            prior_graph=nx.DiGraph(),
        )


def test_router_keeps_most_specific_provenance_for_dotted_families() -> None:
    """Resolves qualified feature labels to their longest matching ESKG family."""
    frame = pd.DataFrame(
        {"signal.camera.value": [1.0, 2.0], "outcome": [0.0, 1.0]}
    )
    prior: nx.DiGraph[Hashable] = nx.DiGraph(
        [("signal.camera.value", "outcome")]
    )
    router = AmarthRouter()
    with patch("amarth.router.DowhyEstimator", return_value=_estimator()):
        result = router.analyze(
            frame,
            "outcome",
            prior_graph=prior,
            feature_node_ids={
                "signal": ("unrelated",),
                "signal.camera": ("camera",),
            },
        )

    [link] = result["causal_links"]
    assert link.source_node_ids == ("camera",)


@pytest.mark.parametrize(
    ("duration", "expected_window", "expected_tau"),
    [
        (timedelta(hours=1), "1h", 5),
        (timedelta(days=2), "1D", 5),
        (timedelta(days=60), "30D", 5),
        (timedelta(days=500), "365D", 5),
    ],
)
def test_dynamic_parameters_follow_observation_horizon(
    duration: timedelta, expected_window: str, expected_tau: int
) -> None:
    """Selects bounded PCMCI lag parameters across supported temporal horizons."""
    frame = pd.DataFrame(
        {
            "timestamp": pd.date_range(
                "2025-01-01", periods=101, freq=duration / 100
            ),
            "value": np.arange(101, dtype=float),
        }
    )
    with patch(
        "amarth.router.discover_graph", return_value=nx.DiGraph()
    ) as discover:
        result = AmarthRouter().analyze(frame, "value", time_col="timestamp")

    params = result["metadata"]["inferred_params"]
    assert params["window_size"] == expected_window
    assert params["tau_max"] == expected_tau
    assert discover.call_count > 0


def test_dynamic_parameters_handle_static_and_invalid_window() -> None:
    """Exposes static defaults and rejects unusable durations at the public boundary."""
    frame = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=6, freq="1h"),
            "value": [1.0] * 6,
        }
    )
    router = AmarthRouter()
    static = router.analyze(frame, "value", prior_graph=nx.DiGraph())

    assert static["metadata"]["inferred_params"] == {
        "window_size": None,
        "tau_max": 0,
        "stability": 0.5,
        "min_window_samples": 2,
    }
    with pytest.raises(ValueError):
        router.analyze(
            frame, "value", time_col="timestamp", window_size="invalid"
        )
    for duration in ("0s", "NaT"):
        with pytest.raises(ValueError, match="positive duration"):
            router.analyze(
                frame, "value", time_col="timestamp", window_size=duration
            )


def test_temporal_missing_values_are_independent_of_future_inputs() -> None:
    """Keep gaps visible, even before a first observation or between vectors."""
    frame = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=4, freq="1s"),
            "value": [np.nan, 1.0, np.nan, 3.0],
            "empty": [np.nan] * 4,
            "vector": [None, [1.0], None, [3.0]],
        }
    )
    router = AmarthRouter()
    temporal = router.analyze(frame, "value", time_col="timestamp")[
        "analysis_frame"
    ]
    static = router.analyze(frame, "value", prior_graph=nx.DiGraph())[
        "analysis_frame"
    ]

    changed = frame.assign(
        value=[np.nan, 1.0, np.nan, 500.0],
        vector=pd.Series([None, [1.0], None, [500.0]], dtype=object),
    )
    revised = router.analyze(changed, "value", time_col="timestamp")[
        "analysis_frame"
    ]
    pd.testing.assert_frame_equal(temporal.iloc[:3], revised.iloc[:3])
    assert temporal["value"].isna().tolist() == [True, False, True, False]
    assert temporal["vector"].isna().tolist() == [True, False, True, False]
    assert static["value"].tolist() == [2.0, 1.0, 2.0, 3.0]
    assert "empty" not in static


@pytest.mark.parametrize("gap", ["short", "missing", "irregular"])
def test_discovery_cannot_bridge_gaps_or_pool_insufficient_windows(
    gap: str,
) -> None:
    """Window membership and elapsed time constrain every lag comparison."""
    frame = _time_frame(40, "cause", "target")
    if gap == "missing":
        frame.loc[20, "target"] = np.nan
    elif gap == "irregular":
        frame = frame.drop(index=20)
    with patch(
        "amarth.router.discover_graph", return_value=nx.DiGraph()
    ) as discover:
        result = AmarthRouter().analyze(
            frame,
            "target",
            time_col="timestamp",
            window_size="20min" if gap == "short" else "1h",
        )
    discover.assert_not_called()
    assert result["causal_links"] == []
    assert result["causal_effects"] == []
    assert result["metadata"]["windows_analyzed"] == 0


def test_excluded_columns_cannot_shorten_the_discovery_horizon() -> None:
    """Missingness outside the selected variables has no statistical role."""
    frame = _time_frame(60, "target", "source")
    router = AmarthRouter(max_pcmci_variables=2)
    with patch(
        "amarth.router.discover_graph", return_value=nx.DiGraph()
    ) as discover:
        clean = router.analyze(frame, "target", time_col="timestamp")
        extra = router.analyze(
            frame.assign(excluded=np.nan), "target", time_col="timestamp"
        )
    assert clean["metadata"] == extra["metadata"]
    assert extra["metadata"]["windows_analyzed"] == 1
    assert extra["metadata"]["samples_processed"] == 60
    assert extra["metadata"]["inferred_params"]["tau_max"] == 3
    assert [call.kwargs["tau_max"] for call in discover.call_args_list] == [
        3,
        3,
    ]


def test_temporal_projection_cannot_fit_pca_on_future_vectors() -> None:
    """Only explicit, fixed coordinates may enter a temporal analysis."""
    frame = _time_frame(4, "target").assign(
        sensor=pd.Series(
            [[float(index), float(index**2)] for index in range(4)],
            dtype=object,
        )
    )
    with patch(
        "amarth.router.PCA", side_effect=AssertionError("temporal fit")
    ) as projector:
        result = AmarthRouter().analyze(
            frame, "target", time_col="timestamp", embedding_col="sensor"
        )
    projector.assert_not_called()
    assert result["analysis_frame"]["sensor.pc1"].tolist() == [
        0.0,
        1.0,
        4.0,
        9.0,
    ]


def test_declared_cadence_must_agree_with_the_observed_grid() -> None:
    """An override must not silently rescale the reported lag."""
    with pytest.raises(ValueError, match="sampling interval"):
        AmarthRouter().analyze(
            _time_frame(30, "cause", "target"),
            "target",
            time_col="timestamp",
            sampling_interval_seconds=1.0,
        )


def test_expand_embeddings_handles_missing_empty_full_and_reduced_vectors() -> (
    None
):
    """Covers missing columns, scalar removal, direct expansion, and PCA."""
    router = AmarthRouter()
    frame = pd.DataFrame({"scalar_only": [1.0, 2.0], "small": [[1.0], [2.0]]})
    expanded = router.analyze(
        frame,
        "small.pc0",
        embedding_cols=("missing", "scalar_only", "small"),
        prior_graph=nx.DiGraph(),
    )["analysis_frame"]

    assert "scalar_only" not in expanded
    assert expanded["small.pc0"].tolist() == [1.0, 2.0]

    large = pd.DataFrame(
        {"embedding": [np.arange(4, dtype=float) + row for row in range(20)]}
    )
    reduced = router.analyze(
        large,
        "embedding.pc0",
        embedding_col="embedding",
        prior_graph=nx.DiGraph(),
    )["analysis_frame"]
    assert list(reduced.columns) == ["embedding.pc0", "embedding.pc1"]


def test_expand_embeddings_rejects_inconsistent_dimensions() -> None:
    """Rejects vector shape drift before causal discovery."""
    frame = pd.DataFrame(
        {"embedding": [[1.0, 2.0], [3.0]], "outcome": [1.0, 2.0]}
    )
    with pytest.raises(ValueError, match="inconsistent dimensions"):
        AmarthRouter().analyze(
            frame,
            "outcome",
            embedding_col="embedding",
            prior_graph=nx.DiGraph(),
        )


def test_windowed_discovery_uses_admissible_window_and_prior_support() -> None:
    """Annotate prior-supported edges within a single eligible window."""
    frame = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=30, freq="1min"),
            "x": np.arange(30, dtype=float),
            "y": np.arange(30, dtype=float),
        }
    )
    discovered: nx.DiGraph[Hashable] = nx.DiGraph()
    discovered.add_edge("x", "y", confidence_score=0.8, optimal_lag=1)
    prior: nx.DiGraph[Hashable] = nx.DiGraph([("x", "y")])
    with (
        patch(
            "amarth.router.discover_graph", return_value=discovered
        ) as discover,
        patch("amarth.router.DowhyEstimator", return_value=_estimator()),
    ):
        result = AmarthRouter().analyze(
            frame,
            "y",
            time_col="timestamp",
            window_size="30min",
            prior_graph=prior,
        )

    discover.assert_called_once()
    assert result["consensus_dag"].edges["x", "y"]["prior_supported"] is True


def test_acyclic_lagged_association_cannot_select_an_adjustment_set() -> None:
    """Z at the outcome time cannot adjust for a treatment two ticks earlier."""
    frame = _time_frame(60, "z", "x", "y")
    dag: nx.DiGraph[Hashable] = nx.DiGraph()
    dag.add_edge("z", "x", optimal_lag=1)
    dag.add_edge("x", "y", optimal_lag=2)
    with (
        patch("amarth.router.discover_graph", return_value=dag),
        patch("amarth.router.DowhyEstimator") as estimator,
    ):
        report = AmarthRouter().analyze(frame, "y", time_col="timestamp")
    estimator.assert_not_called()
    assert report["causal_effects"] == []
    assert len(report["causal_links"]) == 2


@pytest.mark.parametrize("strict", [True, False])
def test_same_instant_never_supplies_a_temporal_lag(strict: bool) -> None:
    """Alias timestamps must not acquire an ordering from their row positions."""
    origin = datetime(2026, 1, 1, tzinfo=UTC)
    stamps = [origin + timedelta(seconds=index) for index in range(30)]
    stamps[-1] = stamps[0].astimezone(timezone(timedelta(hours=2)))
    frame = _time_frame(30, "cause", "outcome").assign(timestamp=stamps)
    original = frame.copy(deep=True)
    with (
        patch("amarth.router.discover_graph") as discovery,
        pytest.raises(ValueError, match="distinct timestamps"),
    ):
        AmarthRouter(strict_dag=strict).analyze(
            frame, "outcome", time_col="timestamp", sampling_interval_seconds=1
        )
    discovery.assert_not_called()
    pd.testing.assert_frame_equal(frame, original)


def test_sparse_temporal_windows_only_group_observed_rows() -> None:
    """Avoids allocating a fixed interval for every gap between observations."""
    frame = pd.DataFrame(
        {
            "timestamp": pd.date_range(
                "2026-01-01", periods=30, freq="10ns", tz="UTC"
            ).append(
                pd.date_range("2026-01-02", periods=30, freq="10ns", tz="UTC")
            ),
            "cause": np.arange(60, dtype=float),
            "outcome": np.arange(60, dtype=float),
        }
    )
    candidate_rows: list[int] = []

    def discover(
        window: pd.DataFrame, **_kwargs: object
    ) -> nx.DiGraph[Hashable]:
        candidate_rows.append(len(window))
        return nx.DiGraph()

    with (
        patch.object(
            pd.DataFrame,
            "resample",
            side_effect=AssertionError("allocated empty windows"),
        ),
        patch("amarth.router.discover_graph", side_effect=discover),
    ):
        AmarthRouter().analyze(
            frame, "outcome", time_col="timestamp", window_size="1us"
        )

    assert candidate_rows == [30, 30]


@pytest.mark.parametrize(
    ("prior_edges", "chosen_columns"),
    [
        ((("prior_cause", "target"),), ("target", "prior_cause", "filler_one")),
        (
            (("prior_cause", "elsewhere"),),
            ("target", "filler_one", "filler_two"),
        ),
        (None, ("target", "filler_one", "filler_two")),
    ],
    ids=["supported-target", "unrelated-prior", "no-prior"],
)
def test_pcmci_budget_prioritizes_target_neighborhood_and_limits_windows(
    prior_edges: tuple[tuple[str, str], ...] | None,
    chosen_columns: tuple[str, ...],
) -> None:
    """Bounds PCMCI variables and windows while retaining ESKG-local causes."""
    frame = _time_frame(90, "filler_one", "filler_two", "prior_cause", "target")
    prior: nx.DiGraph[Hashable] | None = (
        None if prior_edges is None else nx.DiGraph(prior_edges)
    )
    selected: list[tuple[Hashable, ...]] = []
    first_samples: list[list[object]] = []

    def discover(
        window: pd.DataFrame, **_kwargs: object
    ) -> nx.DiGraph[Hashable]:
        selected.append(tuple(window.columns))
        first_samples.append(window["target"].iloc[:1].to_list())
        return nx.DiGraph()

    with patch("amarth.router.discover_graph", side_effect=discover):
        AmarthRouter(max_pcmci_variables=3, max_analysis_windows=2).analyze(
            frame,
            "target",
            time_col="timestamp",
            window_size="30min",
            prior_graph=prior,
        )

    assert selected == [chosen_columns] * 2
    assert first_samples == [[0.0], [60.0]]


def test_feature_budget_stops_reading_prior_after_enough_candidates() -> None:
    """Consumes only enough prior identifiers to fill the feature budget."""
    frame = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=30, freq="1min"),
            "target": np.arange(30, dtype=float),
            "prior": np.arange(30, dtype=float),
            "filler": np.arange(30, dtype=float),
        }
    )
    prior: nx.DiGraph[Hashable] = nx.DiGraph([("prior", "target")])
    selected: list[list[Hashable]] = []

    def predecessors(_node: Hashable) -> Iterator[Hashable]:
        yield "unavailable"
        yield "prior"
        raise AssertionError(
            "query continued after the feature budget was full"
        )

    def discover(
        window: pd.DataFrame, **_kwargs: object
    ) -> nx.DiGraph[Hashable]:
        selected.append(list(window.columns))
        return nx.DiGraph()

    with (
        patch.object(prior, "predecessors", side_effect=predecessors),
        patch("amarth.router.discover_graph", side_effect=discover),
    ):
        AmarthRouter(max_pcmci_variables=2).analyze(
            frame, "target", time_col="timestamp", prior_graph=prior
        )

    assert selected == [["target", "prior"]]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"max_pcmci_variables": 1}, "max_pcmci_variables"),
        ({"max_analysis_windows": 0}, "max_analysis_windows"),
    ],
)
def test_router_rejects_invalid_computation_budgets(
    kwargs: _RouterBounds, message: str
) -> None:
    """Rejects settings that make causal discovery invalid or unbounded."""
    with pytest.raises(ValueError, match=message):
        AmarthRouter(**kwargs)


def test_static_discovery_uses_only_prior_graph_evidence() -> None:
    """Filters ontology evidence to observable scalar variables."""
    frame = pd.DataFrame({"x": [1.0], "y": [2.0], "label": ["a"]})
    prior: nx.DiGraph[Hashable] = nx.DiGraph()
    prior.add_edge("x", "y", confidence_score=0.8)
    prior.add_edge("x", "missing")

    with patch("amarth.router.DowhyEstimator", return_value=_estimator()):
        graph = AmarthRouter().analyze(frame, "y", prior_graph=prior)[
            "consensus_dag"
        ]

    assert list(graph.edges) == [("x", "y")]
    assert graph.edges["x", "y"]["prior_supported"] is True
    assert graph.edges["x", "y"]["method"] == "eskg.prior"


@pytest.mark.parametrize("strict", [False, True])
def test_prior_cannot_grant_counterfactual_eligibility(strict: bool) -> None:
    """Discard prior model claims without mutating the caller's evidence."""
    prior: nx.DiGraph[Hashable] = nx.DiGraph(counterfactual_ready=True)
    prior.add_node("x", supports_counterfactual=True)
    prior.add_edge(
        "x",
        "y",
        supports_counterfactual=True,
        counterfactual_ready=True,
        counterfactual_flags=[True],
        counterfactual_model="legacy",
        confidence_score=0.9,
        source_revision="prior-1",
    )
    original = prior.copy()
    with patch("amarth.router.DowhyEstimator", return_value=_estimator()):
        result = AmarthRouter(strict_dag=strict).analyze(
            _time_frame(3, "x", "y"), "y", prior_graph=prior
        )

    graph = result["consensus_dag"]
    edge = graph.edges["x", "y"]
    assert not graph.graph.get("counterfactual_ready")
    assert not graph.nodes["x"].get("supports_counterfactual")
    assert not edge.get("supports_counterfactual")
    assert not edge.get("counterfactual_ready")
    assert "counterfactual_flags" not in edge
    assert "counterfactual_model" not in edge
    assert edge["source_revision"] == "prior-1"
    assert edge["confidence_score"] == 0.9
    assert result["metadata"]["counterfactual_ready"] is False
    [link] = result["causal_links"]
    assert link.supports_counterfactual is False
    assert prior.graph == original.graph
    assert prior.nodes["x"] == original.nodes["x"]
    assert prior.edges["x", "y"] == original.edges["x", "y"]


def test_static_discovery_requires_prior_graph() -> None:
    """Refuses causal orientation when neither time nor ontology is available."""
    frame = pd.DataFrame({"x": [1.0], "y": [2.0]})
    with pytest.raises(ValueError, match="requires prior_graph"):
        AmarthRouter().analyze(frame, "y")


def test_aggregate_dags_summarizes_supported_edges() -> None:
    """Describe the supporting windows and filter rare links."""
    first: nx.DiGraph[Hashable] = nx.DiGraph()
    first.add_edge(
        "a",
        "b",
        optimal_lag=1,
        effect_size=0.6,
        p_value=0.01,
        q_value=0.02,
        confidence_score=0.8,
        method="pcmci",
    )
    first.add_edge("rare", "edge", confidence_score=0.9)
    second: nx.DiGraph[Hashable] = nx.DiGraph()
    second.add_edge(
        "a",
        "b",
        optimal_lag=3,
        effect_size=1.0,
        p_value=0.03,
        q_value=0.04,
        confidence_score=0.6,
    )

    with (
        patch("amarth.router.discover_graph", side_effect=[first, second]),
        patch("amarth.router.DowhyEstimator", return_value=_estimator()),
    ):
        result = AmarthRouter(strict_dag=True).analyze(
            _time_frame(60, "a", "b"),
            "b",
            time_col="timestamp",
            window_size="30min",
        )

    consensus = result["consensus_dag"]
    assert consensus.has_edge("a", "b")
    assert not result["metadata"]["counterfactual_ready"]
    assert not consensus.has_edge("rare", "edge")
    [link] = result["causal_links"]
    # The former integer median reported lag 2 and a coefficient of 0.8.
    # Neither was observed. Both fields must describe one actual window.
    assert link.lag_steps == 1
    assert link.time_lag_seconds == 60.0
    assert link.effect_size == pytest.approx(0.6)
    assert consensus.edges["a", "b"]["weight"] == link.effect_size
    with pytest.raises(ValueError, match="lag"):
        type(link).model_validate({**link.model_dump(), "lag_steps": 2})
    with pytest.raises(ValueError, match="statistic"):
        type(link).model_validate({**link.model_dump(), "effect_size": 1.0})
    with pytest.raises(ValueError, match="statistic"):
        type(link).model_validate_json(
            link.model_copy(update={"effect_size": -0.8}).model_dump_json()
        )
    assert link.p_value is None
    assert link.q_value is None
    assert link.confidence_score == link.stability == 1.0
    assert [
        (w.lag_steps, w.p_value, w.q_value) for w in link.window_evidence
    ] == [(1, 0.01, 0.02), (3, 0.03, 0.04)]


def test_investigation_keeps_every_test_independent_of_edge_selection() -> None:
    """Compare every slot in two complete families to native Tigramite."""
    rng = np.random.default_rng(832)
    data = rng.normal(size=(160, 2))
    data[2:, 1] += 0.8 * data[1:-1, 0] - 0.7 * data[:-2, 0]
    index = pd.date_range("2026-01-01", periods=160, freq="s", tz="UTC")
    frame = pd.DataFrame(data, columns=["x", "y"], index=index)
    windows = (frame.iloc[:80], frame.iloc[80:])
    with (
        patch("amarth.router.discover_graph") as projection,
        patch("amarth.router.DowhyEstimator") as estimation,
    ):
        reports = AmarthRouter().discover_pcmci_windows(
            windows, tau_max=2, cadence=timedelta(seconds=1)
        )
    projection.assert_not_called()
    estimation.assert_not_called()
    assert len(reports) == 2
    for report, window in zip(reports, windows, strict=True):
        assert report.columns == ("x", "y")
        assert report.samples == 80
        assert report.first_sample == window.index[0]
        assert report.last_sample == window.index[-1]
        assert report.cadence == timedelta(seconds=1)
        assert report.tau_max == 2
        assert (
            type(report).model_validate_json(report.model_dump_json()) == report
        )
        provider = PCMCI(
            dataframe=pp.DataFrame(
                window.to_numpy(dtype=np.float64), var_names=["x", "y"]
            ),
            cond_ind_test=ParCorr(significance="analytic"),
            verbosity=0,
        )
        raw = provider.run_pcmci(
            tau_min=1,
            tau_max=2,
            pc_alpha=0.2,
            alpha_level=0.05,
            max_conds_dim=5,
            fdr_method="none",
        )
        adjusted = provider.run_pcmci(
            tau_min=1,
            tau_max=2,
            pc_alpha=0.2,
            alpha_level=0.05,
            max_conds_dim=5,
            fdr_method="fdr_bh",
        )
        assert len(report.cells) == 8
        seen: set[tuple[int, int, int]] = set()
        for cell in report.cells:
            key = cell.source, cell.target, cell.lag
            seen.add(key)
            assert cell.p_value == pytest.approx(
                raw["p_matrix"].item(*key), abs=0, rel=1e-10
            )
            assert cell.q_value == pytest.approx(
                adjusted["p_matrix"].item(*key), abs=0, rel=1e-10
            )
            assert cell.statistic == pytest.approx(
                raw["val_matrix"].item(*key), abs=1e-12
            )
        assert seen == {
            (i, j, k) for i in range(2) for j in range(2) for k in (1, 2)
        }
        for altered in (
            report.cells[:-1],
            report.cells[1:] + report.cells[:1],
            report.cells[:-1] + report.cells[:1],
        ):
            with pytest.raises(ValueError):
                type(report).model_validate_json(
                    report.model_copy(
                        update={"cells": altered}
                    ).model_dump_json()
                )
        cell = report.cells[0]
        with pytest.raises(ValueError):
            type(cell).model_validate(
                {**cell.model_dump(), "p_value": 0.8, "q_value": 0.2}
            )


def test_investigation_rejects_an_incorrect_full_family_adjustment() -> None:
    """A plausible q >= p cannot stand in for the actual lag-family BH."""
    data = np.random.default_rng(832).normal(size=(80, 2))
    index = pd.date_range("2026-01-01", periods=80, freq="s", tz="UTC")
    frame = pd.DataFrame(data, columns=["x", "y"], index=index)
    p = np.ones((2, 2, 2))
    p[:, :, 0] = np.nan
    p[:, :, 1] = [[0.001, 0.01], [0.1, 0.5]]
    # Correct all four slots independently of lag zero and edge selection.
    q = p.copy()
    q[:, :, 1] = [[0.004, 0.02], [0.4 / 3, 0.5]]
    wrong = q.copy()
    wrong[0, 0, 1] = 0.003
    router = AmarthRouter()
    with (
        patch.object(
            PCMCI,
            "run_pcmci",
            return_value={"p_matrix": p, "val_matrix": np.zeros_like(p)},
        ),
        patch.object(PCMCI, "get_corrected_pvalues", side_effect=[q, wrong]),
    ):
        (report,) = router.discover_pcmci_windows(
            (frame,), tau_max=1, cadence=timedelta(seconds=1)
        )
        with pytest.raises(ValueError, match="BH"):
            router.discover_pcmci_windows(
                (frame,), tau_max=1, cadence=timedelta(seconds=1)
            )
    tampered = report.cells[0].model_copy(update={"q_value": 0.003})
    altered = report.model_copy(update={"cells": (tampered, *report.cells[1:])})
    with pytest.raises(ValueError, match="BH"):
        type(report).model_validate_json(altered.model_dump_json())


def test_investigation_rejects_unsupported_effective_designs() -> None:
    """Validate measurements and the actual MCI history after 2*tau_max."""
    rng = np.random.default_rng(832)
    index = pd.date_range("2026-01-01", periods=80, freq="s", tz="UTC")
    sample = rng.normal(size=(80, 2))
    frame = pd.DataFrame(sample, columns=["x", "y"], index=index)
    impulse = np.zeros(80)
    impulse[0] = 1.0
    invalid = (
        frame.assign(y=impulse),
        frame.assign(y=sample[:, 0] * 2.0),
        frame.assign(y=np.roll(sample[:, 0], 1)),
        frame.assign(y=np.arange(80, dtype=np.int64) + 2**53),
    )
    with patch.object(PCMCI, "run_pcmci") as fit:
        for window in invalid:
            with pytest.raises(ValueError, match="rank|precision"):
                AmarthRouter().discover_pcmci_windows(
                    (window,), tau_max=2, cadence=timedelta(seconds=1)
                )
    fit.assert_not_called()


def test_investigation_checks_the_whole_panel_before_fitting() -> None:
    """Reject silent axis drift, thinning, truncation and future filling."""
    data = np.random.default_rng(832).normal(size=(80, 2))
    index = pd.date_range("2026-01-01", periods=80, freq="s", tz="UTC")
    frame = pd.DataFrame(data, columns=["x", "y"], index=index)
    left, right = frame.iloc[:40], frame.iloc[40:]
    router = AmarthRouter(max_analysis_windows=2, max_pcmci_variables=2)
    with patch.object(PCMCI, "run_pcmci") as fit:
        for windows in (
            (),
            (left, left),
            (right, left),
            (left, right, right),
            (left, right.iloc[:12]),
            (left, right.drop(index=index[52])),
            (left, right[["y", "x"]]),
            (left, right.assign(y=np.nan)),
            (left, right.assign(y=1.0)),
            (left, right.assign(y="1.0")),
            (left, right.assign(y=pd.to_timedelta(np.arange(40), unit="s"))),
            (left, right.rename(columns={"y": "x"})),
            (left.assign(z=0.0),),
            (left.tz_localize(None),),
        ):
            with pytest.raises(ValueError):
                router.discover_pcmci_windows(
                    windows, tau_max=2, cadence=timedelta(seconds=1)
                )
        for step in (0, 2):
            with pytest.raises(ValueError):
                router.discover_pcmci_windows(
                    (left,), tau_max=2, cadence=timedelta(seconds=step)
                )
    fit.assert_not_called()


def test_window_statistics_survive_a_sign_change_and_round_trip() -> None:
    """Compare two fitted windows directly with the pinned Tigramite provider."""
    rng = np.random.default_rng(42)
    values = rng.normal(size=(200, 2))
    values[1:100, 1] += 1.5 * values[:99, 0]
    values[102:, 1] -= 1.5 * values[100:-2, 0]
    frame = pd.DataFrame(values, columns=["x", "y"])
    frame["time"] = pd.date_range("2026-01-01", periods=200, freq="s", tz="UTC")
    report = AmarthRouter().analyze(
        frame, "y", time_col="time", window_size="100s"
    )
    [link] = report["causal_links"]
    assert link.p_value is link.q_value is None
    replay = type(link).model_validate_json(link.model_dump_json())
    assert len(replay.window_evidence) == 2
    single = AmarthRouter().analyze(
        frame.iloc[:100], "y", time_col="time", window_size="100s"
    )
    [one] = single["causal_links"]
    with pytest.raises(ValueError, match="statistic"):
        type(one).model_validate_json(
            one.model_copy(
                update={"effect_size": -one.effect_size}
            ).model_dump_json()
        )
    legacy = one.model_dump_json(
        exclude={"window_evidence": {"__all__": {"statistic"}}}
    )
    assert (
        type(one).model_validate_json(legacy).window_evidence[0].statistic
        is None
    )
    for i, evidence in enumerate(replay.window_evidence):
        source = values[100 * i : 100 * (i + 1)]
        provider = PCMCI(
            dataframe=pp.DataFrame(source, var_names=["x", "y"]),
            cond_ind_test=ParCorr(significance="analytic"),
            verbosity=0,
        )
        raw = provider.run_pcmci(
            tau_min=1,
            tau_max=10,
            pc_alpha=0.2,
            alpha_level=0.05,
            max_conds_dim=5,
            fdr_method="none",
        )
        adjusted = provider.run_pcmci(
            tau_min=1,
            tau_max=10,
            pc_alpha=0.2,
            alpha_level=0.05,
            max_conds_dim=5,
            fdr_method="fdr_bh",
        )
        lag = i + 1
        assert evidence.lag_steps == lag
        assert evidence.p_value == pytest.approx(
            raw["p_matrix"].item(0, 1, lag), abs=0
        )
        assert evidence.q_value == pytest.approx(
            adjusted["p_matrix"].item(0, 1, lag), abs=0
        )
        assert evidence.statistic == pytest.approx(
            raw["val_matrix"].item(0, 1, lag)
        )
        assert evidence.statistic is not None
        assert (evidence.statistic > 0) == (i == 0)
        for invalid in (True, 1.01, float("nan")):
            with pytest.raises(ValueError):
                type(evidence).model_validate(
                    {**evidence.model_dump(), "statistic": invalid}
                )


def test_single_support_does_not_promote_local_significance() -> None:
    """The denominator includes every analyzed window, even empty graphs."""
    positive: nx.DiGraph[Hashable] = nx.DiGraph()
    positive.add_edge(
        "a",
        "b",
        optimal_lag=2,
        p_value=0.01,
        q_value=0.04,
        confidence_score=0.96,
    )
    empty: nx.DiGraph[Hashable] = nx.DiGraph()
    with (
        patch(
            "amarth.router.discover_graph",
            side_effect=[empty, positive, empty, empty],
        ),
        patch("amarth.router.DowhyEstimator", return_value=_estimator()),
    ):
        result = AmarthRouter().analyze(
            _time_frame(121, "a", "b"),
            "b",
            time_col="timestamp",
            window_size="30min",
        )

    [link] = result["causal_links"]
    assert link.p_value is None
    assert link.q_value is None
    assert link.confidence_score == link.stability == 0.25
    assert link.score_kind == "window_support_fraction"
    assert [
        (w.supported, w.lag_steps, w.p_value, w.q_value)
        for w in link.window_evidence
    ] == [
        (False, None, None, None),
        (True, 2, 0.01, 0.04),
        (False, None, None, None),
        (False, None, None, None),
    ]
    assert [w.samples for w in link.window_evidence] == [30] * 4
    start = datetime(2026, 1, 1, tzinfo=UTC)
    for index, window in enumerate(link.window_evidence):
        assert window.first_sample == start + timedelta(minutes=30 * index)
        assert window.last_sample == start + timedelta(minutes=30 * index + 29)
    assert type(link).model_validate_json(link.model_dump_json()) == link
    for changes in (
        {"p_value": 0.01},
        {"confidence_score": 0.96},
        {"window_evidence": tuple(reversed(link.window_evidence))},
    ):
        with pytest.raises(ValueError):
            type(link).model_validate({**link.model_dump(), **changes})
    edge = result["consensus_dag"].edges["a", "b"]
    assert edge["p_value"] is edge["q_value"] is None
    assert edge["window_evidence"] == link.window_evidence


def test_aggregate_dags_handles_empty_and_missing_statistics() -> None:
    """Preserve both delayed directions without effect estimation."""
    router = AmarthRouter(strict_dag=False)
    empty = router.analyze(_time_frame(2, "a", "b"), "b", time_col="timestamp")
    assert len(empty["consensus_dag"]) == 0
    assert empty["metadata"]["counterfactual_ready"] is False

    dag: nx.DiGraph[Hashable] = nx.DiGraph([("a", "b"), ("b", "a")])
    dag.edges["a", "b"]["optimal_lag"] = 1
    dag.edges["b", "a"]["optimal_lag"] = 2
    with (
        patch("amarth.router.discover_graph", return_value=dag),
        patch("amarth.router.DowhyEstimator") as estimator,
    ):
        result = router.analyze(
            _time_frame(40, "a", "b"), "b", time_col="timestamp"
        )

    estimator.assert_not_called()
    assert result["causal_effects"] == []
    assert set(result["consensus_dag"].edges) == {("a", "b"), ("b", "a")}
    assert not result["metadata"]["counterfactual_ready"]
    assert result["metadata"]["samples_processed"] == 40
    assert {link.lag_steps for link in result["causal_links"]} == {1, 2}
    for link in result["causal_links"]:
        assert link.time_lag_seconds == 60.0 * link.lag_steps
        assert link.p_value is None
        assert link.confidence_score == 1.0
        assert not link.supports_counterfactual


@pytest.mark.parametrize("invalid", [0, -1, 4, 1.5, True, None])
def test_feedback_requires_valid_lags_in_every_supporting_window(
    invalid: object,
) -> None:
    """A positive median cannot authorize instantaneous or unknown feedback."""
    first: nx.DiGraph[Hashable] = nx.DiGraph()
    first.add_edge("a", "b", optimal_lag=1)
    first.add_edge("b", "a", optimal_lag=3)
    second = first.copy()
    if invalid is None:
        del second.edges["b", "a"]["optimal_lag"]
    else:
        second.edges["b", "a"]["optimal_lag"] = invalid

    with (
        patch("amarth.router.discover_graph", side_effect=[first, second]),
        patch("amarth.router.DowhyEstimator") as estimator,
        pytest.raises(ValueError, match="lag"),
    ):
        AmarthRouter(strict_dag=False).analyze(
            _time_frame(60, "a", "b"),
            "b",
            time_col="timestamp",
            window_size="30min",
        )
    estimator.assert_not_called()


def test_feedback_option_does_not_authorize_static_cycles() -> None:
    """Prior lag attributes alone cannot establish temporal evidence."""
    prior: nx.DiGraph[Hashable] = nx.DiGraph()
    prior.add_edge("a", "b", optimal_lag=1)
    prior.add_edge("b", "a", optimal_lag=1)
    with (
        patch("amarth.router.DowhyEstimator") as estimator,
        pytest.raises(ValueError, match="cycle"),
    ):
        AmarthRouter(strict_dag=False).analyze(
            _time_frame(30, "a", "b"), "b", prior_graph=prior
        )
    estimator.assert_not_called()


def test_descriptive_lags_never_rewrite_the_observation_frame() -> None:
    """Keep zero and positive lags separate from effect adjustment."""
    frame = _time_frame(30, "cause", "zero", "out").assign(
        zero=np.arange(4, 34, dtype=float),
        out=np.arange(7, 37, dtype=float),
    )
    router = AmarthRouter()
    with patch("amarth.router.discover_graph", return_value=nx.DiGraph()):
        unshifted = router.analyze(frame, "out", time_col="timestamp")
    assert unshifted["metadata"]["samples_processed"] == len(frame)
    assert (
        unshifted["analysis_frame"]["out"].to_list() == frame["out"].to_list()
    )

    dag: nx.DiGraph[Hashable] = nx.DiGraph()
    dag.add_edge("cause", "out", optimal_lag=1)
    dag.add_edge("zero", "out", optimal_lag=0)
    with (
        patch("amarth.router.discover_graph", return_value=dag),
        patch("amarth.router.DowhyEstimator") as estimator,
    ):
        report = router.analyze(frame, "out", time_col="timestamp")

    estimator.assert_not_called()
    assert report["metadata"]["samples_processed"] == 30
    assert {
        link.source_feature: link.lag_steps for link in report["causal_links"]
    } == {"cause": 1, "zero": 0}
    assert report["analysis_frame"]["cause"].tolist() == list(range(30))
    assert report["analysis_frame"]["zero"].tolist() == list(range(4, 34))


def test_estimate_effects_filters_failures_and_failed_refutations() -> None:
    """Retains only estimable, refutation-passing direct antecedents."""
    dag: nx.DiGraph[Hashable] = nx.DiGraph(
        [("good", "out"), ("none", "out"), ("failed", "out"), ("error", "out")]
    )
    frame = pd.DataFrame(
        {
            "good": [1],
            "none": [1],
            "failed": [1],
            "error": [1],
            "out": [1],
            "absent": [0],
        }
    )

    def estimate(
        *, treatment: str, **_kwargs: object
    ) -> CausalEstimateResult | None:
        if treatment == "error":
            raise ValueError("private sample detail")
        if treatment == "none":
            return None
        return _effect(treatment, "out", accepted=treatment == "good")

    record_warning = Mock()
    router = AmarthRouter()
    with (
        patch(
            "amarth.router.DowhyEstimator",
            return_value=Mock(estimate_effect=estimate),
        ),
        patch("amarth.router.logger", new=Mock(warning=record_warning)),
    ):
        result = router.analyze(frame, "out", prior_graph=dag)
        without_path = router.analyze(frame, "absent", prior_graph=dag)

    assert [effect.treatment for effect in result["causal_effects"]] == ["good"]
    assert result["causal_effects"][0].refutation_passed is True
    assert without_path["causal_effects"] == []
    record_warning.assert_called_once_with(
        "causal_effect_estimation_failed",
        treatment="error",
        outcome="out",
        error_type="ValueError",
    )


def test_causal_link_defensively_normalizes_optional_attributes() -> None:
    """Clamps probabilities and defaults malformed optional graph attributes."""
    dag: nx.DiGraph[Hashable] = nx.DiGraph()
    dag.add_edge(
        "source.pc0",
        "target",
        confidence_score=2.0,
        stability=-1.0,
        p_value=2.0,
        q_value=np.nan,
        weight=-0.5,
    )
    frame = pd.DataFrame({"source.pc0": [1.0], "target": [2.0]})
    with patch("amarth.router.DowhyEstimator", return_value=_estimator()):
        result = AmarthRouter().analyze(
            frame,
            "target",
            prior_graph=dag,
            sampling_interval_seconds=1.0,
            feature_node_ids={"source": ("node",)},
        )

    [link] = result["causal_links"]
    assert link.confidence_score == 1.0
    assert link.stability == 0.0
    assert link.p_value == 1.0
    assert link.q_value is None
    assert link.effect_size == -0.5
    assert link.source_node_ids == ("node",)


def test_target_resolution_and_interval() -> None:
    """Covers public target labels and cadence metadata."""
    router = AmarthRouter()
    frame = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=2, freq="4s"),
            "exact": [1, 2],
            "derived.value": [1, 2],
            "embedding.pc0": [1, 2],
        }
    )
    prior: nx.DiGraph[Hashable] = nx.DiGraph()
    assert (
        router.analyze(frame, "exact", prior_graph=prior)["metadata"][
            "target_outcome"
        ]
        == "exact"
    )
    assert (
        router.analyze(frame, "derived", prior_graph=prior)["metadata"][
            "target_outcome"
        ]
        == "derived.value"
    )
    with pytest.raises(ValueError, match="absent or ambiguous"):
        router.analyze(
            frame.assign(**{"derived.other": [1, 2]}),
            "derived",
            prior_graph=prior,
        )

    temporal = router.analyze(frame, "exact", time_col="timestamp")
    single_row = router.analyze(frame.iloc[:1], "exact", time_col="timestamp")
    static = router.analyze(frame, "exact", prior_graph=prior)
    assert temporal["metadata"]["sampling_interval_seconds"] == 4.0
    assert single_row["metadata"]["sampling_interval_seconds"] == 0.0
    assert static["metadata"]["sampling_interval_seconds"] == 0.0


@pytest.mark.parametrize("temporal", [False, True])
def test_strict_router_refuses_untracked_cycle_repairs(temporal: bool) -> None:
    """Neither a prior nor temporal feedback permits dropping a weak edge."""
    cycle: nx.DiGraph[Hashable] = nx.DiGraph()
    cycle.add_edge("a", "b", confidence_score=0.9, optimal_lag=1)
    cycle.add_edge("b", "a", confidence_score=0.1, optimal_lag=2)
    with (
        patch("amarth.router.discover_graph", return_value=cycle),
        patch("amarth.router.DowhyEstimator") as estimator,
        pytest.raises(ValueError, match="cycle"),
    ):
        AmarthRouter().analyze(
            _time_frame(30, "a", "b"),
            "b",
            time_col="timestamp" if temporal else None,
            prior_graph=None if temporal else cycle,
        )
    estimator.assert_not_called()
    assert set(cycle.edges) == {("a", "b"), ("b", "a")}


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
