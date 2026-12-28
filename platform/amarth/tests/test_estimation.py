"""Unit tests for DoWhy and heterogeneous-effect estimation adapters."""

from __future__ import annotations

from collections.abc import Hashable, Mapping
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from typing import Literal, Protocol, TypedDict, TypeIs, runtime_checkable
from unittest.mock import Mock, patch

import lightgbm as lgb
import networkx as nx
import numpy as np
import pandas as pd
import pytest
from amarth.estimation.dowhy import DowhyEstimator, RefutationEvidence
from amarth.estimation.heterogeneous import (
    EmbeddingConfounderEstimator,
    HeterogeneousEstimateResult,
    UnsupportedTreatmentContrast,
)
from amarth.experiment import Investigation, Scope
from amarth.structural import ConditionalEffect

_ESTIMAND = SimpleNamespace(get_backdoor_variables=list[str])


def _causal_model(
    estimate: object,
    *,
    new_effect: float | None = None,
    refute: Mock | None = None,
    identify: Mock | None = None,
) -> Mock:
    """Provides the third-party model operations exercised by the estimators."""
    return Mock(
        identify_effect=identify
        if identify is not None
        else Mock(return_value=_ESTIMAND),
        estimate_effect=Mock(return_value=estimate),
        refute_estimate=refute
        if refute is not None
        else Mock(return_value=SimpleNamespace(new_effect=new_effect)),
    )


def _fresh_refutation_state(
    options: Mapping[str, object],
) -> np.random.RandomState:
    """Check that the refuter receives its own unconsumed NumPy stream."""
    value = options["random_state"]
    assert isinstance(value, np.random.RandomState)
    np.testing.assert_equal(
        value.get_state(), np.random.RandomState(0).get_state()
    )
    return value


class _DowhyBudget(TypedDict, total=False):
    refutation_simulations: int
    confidence_interval_simulations: int
    n_jobs: int


class _HeterogeneousBudget(TypedDict, total=False):
    max_embedding_components: int
    refutation_simulations: int
    n_jobs: int


@pytest.fixture
def scalar_frame() -> pd.DataFrame:
    """Provides scalar treatment, mediator, and outcome observations."""
    return pd.DataFrame(
        {
            "treatment": [0.0, 1.0, 2.0],
            "mediator": [0.5, 1.5, 2.5],
            "outcome": [1.0, 2.0, 4.0],
        }
    )


def test_dowhy_estimates_direct_effect_with_statistics(
    scalar_frame: pd.DataFrame,
) -> None:
    """Maps DoWhy statistics and refutation results into the stable result API."""
    dag: nx.DiGraph[Hashable] = nx.DiGraph()
    dag.add_edge("treatment", "outcome", status="confirmed", weight=0.8)
    get_confidence_intervals = Mock(return_value=(2.1, 2.9))
    estimate = SimpleNamespace(
        value=2.5,
        p_value=0.01,
        stderr=0.2,
        get_confidence_intervals=get_confidence_intervals,
        test_stat_significance=lambda: True,
    )
    refute = Mock(
        return_value=SimpleNamespace(
            estimated_effect=2.5,
            new_effect=2.4,
            refutation_type="Refute: Add a random common cause",
            refutation_result={
                "p_value": np.float64(0.6),
                "is_statistically_significant": np.bool_(False),
            },
        )
    )
    model = _causal_model(estimate, refute=refute)
    with patch("amarth.estimation.dowhy.CausalModel", return_value=model):
        result = DowhyEstimator(
            confidence_interval_simulations=5
        ).estimate_effect(scalar_frame, dag, "treatment", "outcome")

    assert result is not None
    assert result.ate == pytest.approx(2.5)
    assert result.edge_status == "confirmed"
    assert result.is_significant is True
    assert result.refutation_passed is True
    assert result.refutation is not None
    assert result.refutation.status == "not_rejected"
    assert result.refutation.p_value == pytest.approx(0.6)
    assert result.p_value == pytest.approx(0.01)
    assert result.stderr == pytest.approx(0.2)
    assert (result.ci_lower, result.ci_upper) == pytest.approx((2.1, 2.9))
    state = _fresh_refutation_state(refute.call_args.kwargs)
    refute.assert_called_once_with(
        _ESTIMAND,
        estimate,
        method_name="random_common_cause",
        num_simulations=5,
        random_state=state,
        n_jobs=1,
    )
    get_confidence_intervals.assert_called_once_with(
        method="bootstrap", num_simulations=5
    )


def test_dowhy_handles_indirect_and_unavailable_statistics(
    scalar_frame: pd.DataFrame,
) -> None:
    """Defaults safely when an indirect estimate exposes no usable statistics."""
    dag: nx.DiGraph[Hashable] = nx.DiGraph(
        [("treatment", "mediator"), ("mediator", "outcome")]
    )

    class Estimate:
        """Represents a minimal third-party estimate object."""

        value = 1.25
        p_value = "unavailable"
        stderr = object()

        @staticmethod
        def get_confidence_intervals(**_kwargs: object) -> list[str]:
            """Returns an invalid interval to exercise defensive parsing."""
            return ["low", "high"]

        def __str__(self) -> str:
            """Returns the third-party summary."""
            return "minimal estimate"

    model = _causal_model(Estimate())
    with patch("amarth.estimation.dowhy.CausalModel", return_value=model):
        result = DowhyEstimator(
            strict_dag=False, confidence_interval_simulations=5
        ).estimate_effect(
            scalar_frame, dag, "treatment", "outcome", method_name="custom"
        )

    assert result is not None
    assert result.edge_status == "indirect"
    assert result.is_significant is False
    assert result.refutation_passed is False
    assert result.method_name == "custom"
    assert result.p_value is None
    assert result.stderr is None
    assert result.ci_lower is None


def test_dowhy_tolerates_confidence_interval_failure(
    scalar_frame: pd.DataFrame,
) -> None:
    """Does not fail causal estimation when optional intervals are unavailable."""
    dag: nx.DiGraph[Hashable] = nx.DiGraph([("treatment", "outcome")])
    estimate = SimpleNamespace(
        value=1.0,
        p_value=0.2,
        stderr=0.3,
        get_confidence_intervals=Mock(side_effect=RuntimeError("unsupported")),
        test_stat_significance=Mock(return_value=False),
    )
    model = _causal_model(estimate, new_effect=0.9)
    with patch("amarth.estimation.dowhy.CausalModel", return_value=model):
        result = DowhyEstimator(
            confidence_interval_simulations=5
        ).estimate_effect(scalar_frame, dag, "treatment", "outcome")

    assert result is not None
    assert result.is_significant is False
    assert result.ci_lower is None


def test_dowhy_skips_confidence_interval_bootstrap_by_default(
    scalar_frame: pd.DataFrame,
) -> None:
    """Avoids an implicit unbounded bootstrap on the latency-sensitive path."""
    dag: nx.DiGraph[Hashable] = nx.DiGraph([("treatment", "outcome")])
    get_confidence_intervals = Mock()
    estimate = SimpleNamespace(
        value=1.0,
        p_value=0.2,
        stderr=0.3,
        get_confidence_intervals=get_confidence_intervals,
        test_stat_significance=Mock(return_value=False),
    )
    model = _causal_model(estimate, new_effect=0.9)
    with patch("amarth.estimation.dowhy.CausalModel", return_value=model):
        result = DowhyEstimator().estimate_effect(
            scalar_frame, dag, "treatment", "outcome"
        )

    assert result is not None
    assert result.ci_lower is None
    get_confidence_intervals.assert_not_called()


def test_dowhy_returns_none_without_path_or_identification(
    scalar_frame: pd.DataFrame,
) -> None:
    """Short-circuits absent causal paths and unidentifiable estimands."""
    disconnected: nx.DiGraph[Hashable] = nx.DiGraph()
    disconnected.add_nodes_from(["treatment", "outcome"])
    assert (
        DowhyEstimator().estimate_effect(
            scalar_frame, disconnected, "treatment", "outcome"
        )
        is None
    )

    connected: nx.DiGraph[Hashable] = nx.DiGraph([("treatment", "outcome")])
    model = _causal_model(
        None, identify=Mock(side_effect=ValueError("not identifiable"))
    )
    with patch("amarth.estimation.dowhy.CausalModel", return_value=model):
        assert (
            DowhyEstimator().estimate_effect(
                scalar_frame, connected, "treatment", "outcome"
            )
            is None
        )


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("status", ["confirmed", "conflict_dir"])
def test_dowhy_refuses_cycles_before_selecting_edges(
    strict: bool, status: str, scalar_frame: pd.DataFrame
) -> None:
    """A low weight or disputed direction cannot authorize a graph revision."""
    graph: nx.DiGraph[Hashable] = nx.DiGraph()
    graph.add_edge("treatment", "outcome", weight=0.8)
    graph.add_edge("outcome", "mediator", weight=0.6)
    graph.add_edge("mediator", "treatment", weight=0.1, status=status)
    original = graph.copy()
    with (
        patch("amarth.estimation.dowhy.CausalModel") as model,
        pytest.raises(ValueError, match="cycle"),
    ):
        DowhyEstimator(strict_dag=strict).estimate_effect(
            scalar_frame, graph, "treatment", "outcome"
        )
    model.assert_not_called()
    assert dict(graph.edges) == dict(original.edges)


def test_dowhy_strict_mode_refuses_unresolved_direction(
    scalar_frame: pd.DataFrame,
) -> None:
    """An acyclic graph can still contain a disputed adjustment edge."""
    graph: nx.DiGraph[Hashable] = nx.DiGraph()
    graph.add_edge("treatment", "outcome")
    graph.add_edge("mediator", "outcome", status="conflict_dir")
    with (
        patch("amarth.estimation.dowhy.CausalModel") as model,
        pytest.raises(ValueError, match="direction"),
    ):
        DowhyEstimator().estimate_effect(
            scalar_frame, graph, "treatment", "outcome"
        )
    model.assert_not_called()
    assert graph.has_edge("mediator", "outcome")


def test_permissive_dowhy_keeps_complete_acyclic_input(
    scalar_frame: pd.DataFrame,
) -> None:
    """An explicit permissive call retains the caller's disputed orientation."""
    graph: nx.DiGraph[Hashable] = nx.DiGraph()
    graph.add_edge("treatment", "outcome")
    graph.add_edge("mediator", "outcome", status="conflict_dir")
    supplied: list[nx.DiGraph[Hashable]] = []

    def record_model(*, graph: nx.DiGraph[Hashable], **_kwargs: object) -> Mock:
        supplied.append(graph)
        return _causal_model(SimpleNamespace(value=1.0))

    with patch("amarth.estimation.dowhy.CausalModel", side_effect=record_model):
        result = DowhyEstimator(
            strict_dag=False, refutation_simulations=0
        ).estimate_effect(scalar_frame, graph, "treatment", "outcome")

    assert result is not None
    [candidate] = supplied
    assert candidate is not graph
    assert dict(candidate.edges) == dict(graph.edges)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"refutation_simulations": -1}, "refutation_simulations"),
        (
            {"confidence_interval_simulations": -1},
            "confidence_interval_simulations",
        ),
        ({"n_jobs": 0}, "n_jobs"),
    ],
)
def test_dowhy_estimator_rejects_invalid_computation_budgets(
    kwargs: _DowhyBudget, message: str
) -> None:
    """Rejects resource settings that cannot produce bounded execution."""
    with pytest.raises(ValueError, match=message):
        DowhyEstimator(**kwargs)


@pytest.fixture
def embedding_frame() -> pd.DataFrame:
    """Provide vector and scalar columns for separate preparation and fitting tests."""
    return pd.DataFrame(
        {
            "embedding": [
                np.array([0.1, 0.2]),
                np.array([0.2, 0.4]),
                np.array([0.3, 0.6]),
            ],
            "treatment": [0.0, 1.0, 2.0],
            "outcome": [1.0, 2.0, 4.0],
            "prior": [2.0, 2.5, 3.0],
            "mediator": [0.5, 1.0, 1.5],
        }
    )


def _fit_scalar(
    estimator: EmbeddingConfounderEstimator,
    frame: pd.DataFrame,
    *,
    contrast: tuple[float, float] = (0.0, 1.0),
) -> HeterogeneousEstimateResult | None:
    """Supply a scalar modifier under a declared backdoor hypothesis."""
    graph: nx.DiGraph[Hashable] = nx.DiGraph(
        [("prior", "treatment"), ("prior", "outcome"), ("treatment", "outcome")]
    )
    return estimator.estimate_effect(
        frame.loc[:, ["prior", "treatment", "outcome"]],
        "treatment",
        "outcome",
        dag=graph,
        pre_treatment_modifier="prior",
        contrast=contrast,
    )


@pytest.mark.parametrize(
    "edges",
    [
        None,
        (("embedding", "outcome"),),
        (("embedding", "treatment"),),
        (("treatment", "outcome"),),
        (("treatment", "embedding"), ("embedding", "outcome")),
        (
            ("embedding", "outcome"),
            ("outcome", "treatment"),
            ("treatment", "outcome"),
        ),
        (
            ("embedding", "outcome"),
            ("treatment", "outcome"),
            ("hidden", "treatment"),
        ),
        (("embedding", "outcome"), ("treatment", "outcome")),
        (
            ("embedding", "outcome"),
            ("embedding", "treatment"),
            ("treatment", "outcome"),
        ),
    ],
    ids=[
        "no-hypothesis",
        "missing-treatment",
        "missing-outcome",
        "missing-modifier",
        "post-treatment",
        "cyclic",
        "unobserved-parent",
        "vector-as-modifier",
        "vector-as-adjustment",
    ],
)
def test_dml_rejects_unjustified_vector_roles_before_identification(
    embedding_frame: pd.DataFrame, edges: tuple[tuple[str, str], ...] | None
) -> None:
    """A vector cannot supply a missing DAG or silently replace its nodes."""
    graph: nx.DiGraph[Hashable] | None = (
        None if edges is None else nx.DiGraph(edges)
    )
    unavailable = _causal_model(
        None, identify=Mock(side_effect=ValueError("not admitted"))
    )
    with (
        patch(
            "amarth.estimation.heterogeneous.CausalModel",
            return_value=unavailable,
        ) as provider,
        pytest.raises(ValueError),
    ):
        EmbeddingConfounderEstimator().estimate_effect(
            embedding_frame, "treatment", "outcome", "embedding", graph
        )
    provider.assert_not_called()


@pytest.mark.parametrize(
    "edges",
    [
        None,
        "xy",
        "zy",
        "zx",
        "xy xz zy",
        "xm mz zy",
        "xy yz zy",
        "xy zy ux",
        "xy zw",
        "zx zy",
    ],
)
def test_scalar_modifier_requires_complete_pre_treatment_dag(
    edges: str | None,
) -> None:
    """Reject missing roles, hidden parents, cycles, descendants and missing paths."""
    frame = pd.DataFrame(
        np.random.default_rng(42).normal(size=(16, 5)), columns=list("xyzmw")
    )
    dag: nx.DiGraph[Hashable] | None = None
    if edges is not None:
        dag = nx.DiGraph([(edge[0], edge[1]) for edge in edges.split()])
        frame = frame.loc[:, [name for name in frame if name in dag]]
    with (
        patch("amarth.estimation.heterogeneous.CausalModel") as provider,
        pytest.raises(ValueError, match="DML"),
    ):
        EmbeddingConfounderEstimator().estimate_effect(
            frame, "x", "y", dag=dag, pre_treatment_modifier="z"
        )
    provider.assert_not_called()


def test_pre_treatment_declaration_does_not_make_a_vector_scalar(
    embedding_frame: pd.DataFrame,
) -> None:
    """A graph naming the original vector cannot authorize its projection."""
    graph: nx.DiGraph[Hashable] = nx.DiGraph(
        [
            ("embedding", "treatment"),
            ("embedding", "outcome"),
            ("treatment", "outcome"),
        ]
    )
    with (
        patch("amarth.estimation.heterogeneous.CausalModel") as provider,
        pytest.raises(ValueError, match="scalar"),
    ):
        EmbeddingConfounderEstimator().estimate_effect(
            embedding_frame.loc[:, list(graph)],
            "treatment",
            "outcome",
            dag=graph,
            pre_treatment_modifier="embedding",
        )
    provider.assert_not_called()


@pytest.mark.parametrize("adjustment", [[], ["m"], ["unknown"]])
def test_conditional_effect_checks_the_joint_conditioning_set(
    adjustment: list[str],
) -> None:
    """Conditioning on z opens x <- a -> z <- b -> y without extra adjustment."""
    edges = "ax az bz by zy xm my"
    dag: nx.DiGraph[Hashable] = nx.DiGraph(
        [(e[0], e[1]) for e in edges.split()]
    )
    frame = pd.DataFrame(
        np.random.default_rng(42).normal(size=(16, 6)), columns=list("xyzmab")
    )
    fit = Mock()
    model = Mock(
        identify_effect=Mock(
            return_value=SimpleNamespace(
                get_backdoor_variables=lambda: adjustment
            )
        ),
        estimate_effect=fit,
    )
    with patch(
        "amarth.estimation.heterogeneous.CausalModel", return_value=model
    ):
        result = EmbeddingConfounderEstimator().estimate_effect(
            frame, "x", "y", dag=dag, pre_treatment_modifier="z"
        )
    assert result is None
    fit.assert_not_called()


@pytest.mark.parametrize("confounded", [False, True])
def test_conditional_effect_preserves_declared_modifier_and_graph(
    confounded: bool,
) -> None:
    """Changing effect heterogeneity alone must not create a common cause."""
    edges = [("x", "y"), ("z", "y"), ("w", "y"), ("x", "m"), ("m", "y")]
    if confounded:
        edges.append(("z", "x"))
    plan = Investigation.model_validate(
        {
            "version": 1,
            "variables": [
                {"name": n, "feature": f"sensor.{n}"} for n in "xzymw"
            ],
            "treatment": "x",
            "outcome": "y",
            "modifier": "z",
            "control": -0.5,
            "intervention": 0.5,
            "graphs": [
                {
                    "name": "conditional",
                    "edges": [{"source": u, "target": v} for u, v in edges],
                    "assumptions": ["causal_sufficiency", "independent_errors"],
                }
            ],
        }
    )
    frame = pd.DataFrame(
        np.random.default_rng(42).normal(size=(160, 5)), columns=list("xzymw")
    )
    original = frame.copy()
    scope = Scope(plan, 1, frame, plan.graphs[0])

    def inspect_model(
        *,
        data: pd.DataFrame,
        graph: nx.DiGraph[Hashable] | None,
        effect_modifiers: list[str],
        common_causes: list[Hashable] | None = None,
        **_kwargs: object,
    ) -> Mock:
        assert graph is not None
        assert set(graph.edges) == set(edges)
        assert effect_modifiers == ["z"]
        assert common_causes is None
        pd.testing.assert_series_equal(data["z"], original["z"])
        return _causal_model(
            None, identify=Mock(side_effect=ValueError("no adjustment"))
        )

    with patch(
        "amarth.estimation.heterogeneous.CausalModel", side_effect=inspect_model
    ) as provider:
        (finding,) = ConditionalEffect().evaluate(scope)
    provider.assert_called_once()
    assert finding.status == "abstained"
    pd.testing.assert_frame_equal(frame, original)


@pytest.mark.parametrize("subset", [True, False])
@pytest.mark.parametrize(
    ("probability", "significant", "status"),
    [
        (0.05, True, "rejected"),
        (0.01, np.bool_(True), "rejected"),
        (0.05, False, "indeterminate"),
        (0.6, True, "indeterminate"),
        (None, False, "indeterminate"),
        (float("nan"), False, "indeterminate"),
        (float("inf"), False, "indeterminate"),
        (1.2, False, "indeterminate"),
        (True, False, "indeterminate"),
        (0.8, None, "indeterminate"),
        (0.8, 0, "indeterminate"),
    ],
)
def test_refit_effect_alone_cannot_validate_either_estimator(
    embedding_frame: pd.DataFrame,
    subset: bool,
    probability: object,
    significant: object,
    status: str,
) -> None:
    """A rejected or malformed refutation must not override estimation evidence."""
    label = (
        "Refute: Use a subset of data"
        if subset
        else "Refute: Add a random common cause"
    )
    refutation = SimpleNamespace(
        estimated_effect=2.0,
        new_effect=1.9,
        refutation_type=label,
        refutation_result={
            "p_value": probability,
            "is_statistically_significant": significant,
        },
    )
    wrapper = SimpleNamespace(
        effect=Mock(return_value=np.array([1.0, 2.0, 3.0])),
        estimator=SimpleNamespace(
            ate_inference=Mock(
                return_value=SimpleNamespace(
                    pvalue=Mock(return_value=np.array([0.03]))
                )
            )
        ),
    )
    estimate = SimpleNamespace(value=2.0, p_value=0.03, estimator=wrapper)
    model = _causal_model(estimate, refute=Mock(return_value=refutation))
    if subset:
        with patch(
            "amarth.estimation.heterogeneous.CausalModel", return_value=model
        ):
            result = _fit_scalar(
                EmbeddingConfounderEstimator(), embedding_frame
            )
    else:
        dag: nx.DiGraph[Hashable] = nx.DiGraph([("treatment", "outcome")])
        with patch("amarth.estimation.dowhy.CausalModel", return_value=model):
            result = DowhyEstimator().estimate_effect(
                embedding_frame, dag, "treatment", "outcome"
            )
    assert result is not None
    assert result.p_value == pytest.approx(0.03)
    assert not result.refutation_passed
    assert result.refutation is not None
    assert result.refutation.status == status
    expected = probability if status == "rejected" else None
    assert result.refutation.p_value == expected


@pytest.mark.parametrize(
    ("field", "invalid"),
    [
        ("new_effect", float("inf")),
        ("new_effect", None),
        ("new_effect", True),
        ("new_effect", [1.9]),
        ("estimated_effect", 17.0),
        ("refutation_result", None),
        ("refutation_type", "Refute: Add a random common cause"),
    ],
)
def test_non_rejection_requires_matching_finite_evidence(
    field: str, invalid: object
) -> None:
    """A valid-looking decision cannot certify another method or estimand."""
    fields: dict[str, object] = {
        "estimated_effect": 2.0,
        "new_effect": 1.9,
        "refutation_type": "Refute: Use a subset of data",
        "refutation_result": {
            "p_value": 0.8,
            "is_statistically_significant": False,
        },
    }
    fields[field] = invalid
    evidence = RefutationEvidence.from_dowhy(
        SimpleNamespace(**fields),
        method="data_subset_refuter",
        ate=2.0,
        simulations=5,
    )
    assert evidence.status == "indeterminate"
    assert evidence.p_value is None
    assert not evidence.passed


@pytest.mark.parametrize(
    ("raw_p_value", "expected_p_value"),
    [
        ((0.04,), 0.04),
        ((), None),
        ((float("inf"),), None),
        ((-0.1,), None),
        ((1.1,), None),
        ((0.01, 0.99), None),
        ((True,), None),
        ((0.0,), 0.0),
        ((1.0,), 1.0),
    ],
    ids=[
        "ordinary",
        "absent",
        "nonfinite",
        "below-zero",
        "above-one",
        "multiple-outcomes",
        "boolean",
        "zero",
        "one",
    ],
)
@pytest.mark.parametrize(
    "extra_edges",
    [
        (
            ("prior", "treatment"),
            ("treatment", "mediator"),
            ("mediator", "outcome"),
        ),
        (("mediator", "outcome"),),
        (("prior", "treatment"),),
        (),
    ],
    ids=["mediated", "other-outcome-parent", "dual-role", "modifier-only"],
)
def test_heterogeneous_estimator_preserves_scalar_roles_and_estimates_cates(
    embedding_frame: pd.DataFrame,
    raw_p_value: tuple[float, ...],
    expected_p_value: float | None,
    extra_edges: tuple[tuple[str, str], ...],
) -> None:
    """The declared scalar stays the only modifier even if it is also a parent of X."""
    dag: nx.DiGraph[Hashable] = nx.DiGraph(
        [("treatment", "outcome"), ("prior", "outcome"), *extra_edges]
    )
    frame = embedding_frame.loc[:, list(dag)]
    inference = SimpleNamespace(pvalue=Mock(return_value=np.array(raw_p_value)))
    econml_wrapper = SimpleNamespace(
        effect=Mock(return_value=np.array([1.0, 2.0, 3.0])),
        estimator=SimpleNamespace(ate_inference=Mock(return_value=inference)),
    )
    estimate = SimpleNamespace(estimator=econml_wrapper)
    refute = Mock(
        return_value=SimpleNamespace(
            estimated_effect=2.0,
            new_effect=1.9,
            refutation_type="Refute: Use a subset of data",
            refutation_result={
                "p_value": 0.3,
                "is_statistically_significant": False,
            },
        )
    )
    model = _causal_model(estimate, refute=refute)
    received_method_params: dict[str, object] = {}

    def record_model(
        *,
        graph: nx.DiGraph[Hashable],
        effect_modifiers: list[str],
        **kwargs: object,
    ) -> Mock:
        assert graph is not dag
        assert set(graph.edges) == set(dag.edges)
        assert effect_modifiers == ["prior"]
        assert "common_causes" not in kwargs
        return model

    def record_estimate(
        _estimand: object,
        *,
        method_params: Mapping[str, object],
        effect_modifiers: list[str],
        **_kwargs: object,
    ) -> object:
        assert effect_modifiers == ["prior"]
        received_method_params.update(method_params)
        return estimate

    model.estimate_effect = record_estimate
    with patch(
        "amarth.estimation.heterogeneous.CausalModel", side_effect=record_model
    ):
        result = EmbeddingConfounderEstimator(n_jobs=4).estimate_effect(
            frame,
            "treatment",
            "outcome",
            dag=dag,
            pre_treatment_modifier="prior",
        )

    assert result is not None
    assert result.ate == pytest.approx(2.0)
    assert result.cate_std == pytest.approx(np.std([1.0, 2.0, 3.0]))
    if expected_p_value is None:
        assert result.p_value is None
    else:
        assert result.p_value == pytest.approx(expected_p_value)
    assert result.refutation_passed is True
    assert result.refutation is not None
    assert result.refutation.method == "data_subset_refuter"
    assert result.refutation.status == "not_rejected"
    assert result.refutation.p_value == pytest.approx(0.3)
    assert received_method_params["fit_params"] == {"inference": "auto"}
    state = _fresh_refutation_state(refute.call_args.kwargs)
    refute.assert_called_once_with(
        _ESTIMAND,
        estimate,
        method_name="data_subset_refuter",
        subset_fraction=0.8,
        num_simulations=5,
        random_state=state,
        n_jobs=1,
    )


def test_heterogeneous_estimator_handles_unidentifiable_and_missing_p_value(
    embedding_frame: pd.DataFrame,
) -> None:
    """Handles optional DoWhy failures without leaking third-party exceptions."""
    unidentifiable = _causal_model(
        None, identify=Mock(side_effect=ValueError("unknown"))
    )
    record_error = Mock()
    with (
        patch(
            "amarth.estimation.heterogeneous.CausalModel",
            return_value=unidentifiable,
        ),
        patch(
            "amarth.estimation.heterogeneous.logger",
            new=Mock(error=record_error),
        ),
    ):
        result = _fit_scalar(EmbeddingConfounderEstimator(), embedding_frame)
    assert result is None
    record_error.assert_called_once_with(
        "unidentifiable_effect", error_type="ValueError"
    )

    econml_wrapper = SimpleNamespace(
        effect=Mock(return_value=np.array([2.0, 2.0, 2.0])),
        estimator=SimpleNamespace(
            ate_inference=Mock(side_effect=RuntimeError("not available"))
        ),
    )
    model = _causal_model(SimpleNamespace(estimator=econml_wrapper))
    record_warning = Mock()
    with (
        patch(
            "amarth.estimation.heterogeneous.CausalModel", return_value=model
        ),
        patch(
            "amarth.estimation.heterogeneous.logger",
            new=Mock(warning=record_warning),
        ),
    ):
        result = _fit_scalar(
            EmbeddingConfounderEstimator(discrete_treatment=True),
            embedding_frame.assign(treatment=[0.0, 1.0, 0.0]),
        )
    assert result is not None
    assert result.p_value is None
    assert result.refutation_passed is False
    record_warning.assert_called_once_with(
        "failed_to_extract_p_value", error_type="RuntimeError"
    )


class _NuisanceInitialization(TypedDict):
    model_y: object
    model_t: object
    cv: object


class _NuisanceMethodParameters(TypedDict):
    init_params: _NuisanceInitialization


def _fit_for_contract(
    estimator: EmbeddingConfounderEstimator, frame: pd.DataFrame
) -> tuple[pd.DataFrame, list[str], _NuisanceInitialization]:
    """Captures the prepared data and nuisance models passed to the causal library."""
    datasets: list[tuple[pd.DataFrame, list[str]]] = []
    initialization: list[_NuisanceInitialization] = []
    fitted = SimpleNamespace(
        estimator=SimpleNamespace(
            effect=Mock(return_value=np.ones(len(frame))),
            estimator=SimpleNamespace(
                ate_inference=Mock(
                    return_value=SimpleNamespace(
                        pvalue=Mock(return_value=np.array([0.5]))
                    )
                )
            ),
        )
    )
    model = _causal_model(fitted)

    def record_model(
        *, data: pd.DataFrame, effect_modifiers: list[str], **_kwargs: object
    ) -> Mock:
        datasets.append((data, effect_modifiers))
        return model

    def record_estimate(
        _estimand: object,
        *,
        method_params: _NuisanceMethodParameters,
        **_kwargs: object,
    ) -> object:
        initialization.append(method_params["init_params"])
        return fitted

    model.estimate_effect = record_estimate
    with patch(
        "amarth.estimation.heterogeneous.CausalModel", side_effect=record_model
    ):
        result = _fit_scalar(estimator, frame)

    assert result is not None
    [(processed, features)] = datasets
    [options] = initialization
    return processed, features, options


@pytest.mark.parametrize(
    "doses",
    [(0.0, 0.0, 0.0), (0.0, 2.0, 0.0), (0.0, 1.0, 2.0)],
)
def test_binary_adapter_requires_both_declared_arms_before_fit(
    embedding_frame: pd.DataFrame, doses: tuple[float, float, float]
) -> None:
    """A missing or extra arm cannot become a 0-to-1 unit coefficient."""
    fit = Mock()
    model = _causal_model(None)
    model.estimate_effect = fit
    with (
        patch(
            "amarth.estimation.heterogeneous.CausalModel", return_value=model
        ),
        pytest.raises(UnsupportedTreatmentContrast),
    ):
        _fit_scalar(
            EmbeddingConfounderEstimator(discrete_treatment=True),
            embedding_frame.assign(treatment=list(doses)),
        )
    fit.assert_not_called()


@pytest.mark.parametrize(
    ("samples", "depth", "estimators", "folds", "min_child"),
    [
        (100, 2, 24, 2, 20),
        (1_000, 3, 32, 2, 20),
        (10_000, 4, 64, 3, 200),
        (100_000, 5, 96, 3, 500),
    ],
)
def test_nuisance_models_scale_with_sample_count(
    samples: int,
    depth: int,
    estimators: int,
    folds: int,
    min_child: int,
) -> None:
    """Constrains LightGBM complexity across supported dataset sizes."""
    frame = pd.DataFrame(
        {
            "prior": np.arange(samples) // 2,
            "treatment": np.arange(samples) % 2,
            "outcome": 1.0,
        }
    )
    _, _, options = _fit_for_contract(
        EmbeddingConfounderEstimator(
            discrete_treatment=True, refutation_simulations=0
        ),
        frame,
    )

    model_y = options["model_y"]
    assert isinstance(model_y, lgb.LGBMRegressor)
    assert isinstance(options["model_t"], lgb.LGBMClassifier)
    assert model_y.max_depth == depth
    assert model_y.n_estimators == estimators
    assert model_y.min_child_samples == min_child
    assert model_y.n_jobs == 1
    assert options["cv"] == folds


def test_continuous_treatment_uses_regression_nuisance_model(
    embedding_frame: pd.DataFrame,
) -> None:
    """Uses a regressor for a continuous treatment nuisance model."""
    _, _, options = _fit_for_contract(
        EmbeddingConfounderEstimator(refutation_simulations=0), embedding_frame
    )
    assert isinstance(options["model_t"], lgb.LGBMRegressor)


@pytest.mark.parametrize(
    "embeddings",
    [[], [[], []], [[1.0], [1.0, 2.0]], [[float("inf")]], [[[1.0]]]],
    ids=["empty-frame", "empty-vectors", "ragged", "nonfinite", "nested"],
)
def test_embedding_boundary_rejects_invalid_vectors(
    embeddings: list[object],
) -> None:
    """Reject invalid vector input during descriptive preparation."""
    frame = pd.DataFrame(
        {
            "embedding": embeddings,
            "treatment": [1.0] * len(embeddings),
            "outcome": [2.0] * len(embeddings),
        }
    )
    with (
        patch("amarth.estimation.heterogeneous.CausalModel") as model,
        pytest.raises(
            ValueError, match="non-empty, finite vectors of equal width"
        ),
    ):
        EmbeddingConfounderEstimator().prepare_embeddings(frame, "embedding")

    model.assert_not_called()


@pytest.mark.parametrize(
    ("third_party_estimate", "message"),
    [
        (SimpleNamespace(), "an estimate without an estimator"),
        (
            SimpleNamespace(estimator=object()),
            "an estimator without a treatment effect",
        ),
        (
            SimpleNamespace(
                estimator=SimpleNamespace(
                    effect=Mock(return_value="not numeric")
                )
            ),
            "EconML returned a non-numeric result",
        ),
    ],
)
def test_heterogeneous_estimator_rejects_invalid_effect_results(
    embedding_frame: pd.DataFrame,
    third_party_estimate: object,
    message: str,
) -> None:
    """Rejects invalid vendor outputs before they can become a causal claim."""
    with (
        patch(
            "amarth.estimation.heterogeneous.CausalModel",
            return_value=_causal_model(third_party_estimate),
        ),
        pytest.raises(TypeError, match=message),
    ):
        _fit_scalar(
            EmbeddingConfounderEstimator(refutation_simulations=0),
            embedding_frame,
        )


@pytest.mark.parametrize(
    "effects",
    [
        [],
        [1.0],
        [1.0, float("nan"), 2.0],
        [1.0, 2.0, float("inf")],
        [[1.0, 2.0, 3.0]],
        np.ma.array([1.0, 2.0, 3.0], mask=[False, True, False]),
    ],
)
def test_effect_output_requires_one_finite_scalar_per_observation(
    embedding_frame: pd.DataFrame, effects: object
) -> None:
    estimate = SimpleNamespace(
        estimator=SimpleNamespace(
            effect=Mock(return_value=np.asanyarray(effects))
        )
    )
    with (
        patch(
            "amarth.estimation.heterogeneous.CausalModel",
            return_value=_causal_model(estimate),
        ),
        pytest.raises(ValueError, match="one finite effect"),
    ):
        _fit_scalar(
            EmbeddingConfounderEstimator(refutation_simulations=0),
            embedding_frame,
        )


@runtime_checkable
class _EconML(Protocol):
    def LinearDML(self, **options: object) -> object: ...


@runtime_checkable
class _DirectDML(Protocol):
    def fit(
        self, *, Y: object, T: object, X: object, W: None, inference: str
    ) -> object: ...

    def ate_interval(
        self, X: object, *, T0: int, T1: int, alpha: float
    ) -> object: ...

    def effect_interval(
        self, X: object, *, T0: int, T1: int, alpha: float
    ) -> object: ...


def _provider_pair(value: object) -> TypeIs[tuple[object, ...]]:
    return isinstance(value, tuple)


def test_observed_mean_interval_matches_independent_econml_fit() -> None:
    """Compare the same fixed-X mean, including its nonzero modifier shift."""
    rng = np.random.default_rng(349)
    x = rng.uniform(-1.0, 2.0, 1024)
    t = rng.binomial(1, 0.5, 1024)
    y = x + (1 + x) * t + rng.normal(size=1024)
    frame = pd.DataFrame({"X": x, "T": t, "Y": y})
    dag: nx.DiGraph[Hashable] = nx.DiGraph([("T", "Y"), ("X", "Y")])
    result = EmbeddingConfounderEstimator(
        discrete_treatment=True, refutation_simulations=0, n_jobs=1
    ).estimate_effect(
        frame.copy(),
        "T",
        "Y",
        dag=dag,
        pre_treatment_modifier="X",
        interval_design="randomized_binary",
        interval_modifiers=(-0.5, 0.5),
    )
    assert result is not None
    assert result.observed_mean_ci95 is not None

    package = import_module("econml.dml")
    assert isinstance(package, _EconML)
    model = package.LinearDML(
        model_y=lgb.LGBMRegressor(
            n_estimators=32,
            max_depth=3,
            num_leaves=7,
            min_child_samples=20,
            learning_rate=0.05,
            n_jobs=1,
            verbose=-1,
        ),
        model_t=lgb.LGBMClassifier(
            n_estimators=32,
            max_depth=3,
            num_leaves=7,
            min_child_samples=20,
            learning_rate=0.05,
            n_jobs=1,
            verbose=-1,
        ),
        discrete_treatment=True,
        linear_first_stages=False,
        cv=2,
        random_state=0,
        use_ray=False,
    )
    assert isinstance(model, _DirectDML)
    model.fit(
        Y=frame["Y"], T=frame[["T"]], X=frame[["X"]], W=None, inference="auto"
    )
    interval = model.ate_interval(
        frame[["X"]].to_numpy(dtype=np.float64), T0=0, T1=1, alpha=0.05
    )
    assert _provider_pair(interval) and len(interval) == 2
    np.testing.assert_allclose(
        result.observed_mean_ci95,
        np.asarray(interval, dtype=np.float64).reshape(-1),
        rtol=0,
        atol=1e-10,
    )

    assert tuple(x for x, _ in result.modifier_ci95) == (-0.5, 0.5)
    for point, observed in result.modifier_ci95:
        expected = model.effect_interval(
            np.array([[point]]), T0=0, T1=1, alpha=0.05
        )
        assert _provider_pair(expected) and len(expected) == 2
        assert observed is not None
        np.testing.assert_allclose(
            observed,
            np.asarray(expected, dtype=np.float64).reshape(-1),
            rtol=0,
            atol=1e-10,
        )


def _point_fit(
    fitted: object,
    *,
    points: tuple[float, ...] = (0.5,),
    design: Literal["randomized_binary"] | None = "randomized_binary",
    binary: bool = True,
    reversed_arms: bool = False,
    parent: bool = False,
    repeated: bool = False,
) -> HeterogeneousEstimateResult:
    x = np.array(
        [-1, -1, 0, 0, 1, 1] if repeated else [-2, -1, 0, 1, 1.5, 2],
        dtype=np.float64,
    )
    frame = pd.DataFrame({"X": x, "T": [0, 1] * 3, "Y": x**2})
    dag: nx.DiGraph[Hashable] = nx.DiGraph([("T", "Y"), ("X", "Y")])
    if parent:
        dag.add_edge("X", "T")
    wrapper = SimpleNamespace(effect=Mock(return_value=1 + x), estimator=fitted)
    with patch(
        "amarth.estimation.heterogeneous.CausalModel",
        return_value=_causal_model(SimpleNamespace(estimator=wrapper)),
    ):
        result = EmbeddingConfounderEstimator(
            discrete_treatment=binary, refutation_simulations=0
        ).estimate_effect(
            frame,
            "T",
            "Y",
            dag=dag,
            pre_treatment_modifier="X",
            contrast=(1.0, 0.0) if reversed_arms else (0.0, 1.0),
            interval_modifiers=points,
            interval_design=design,
        )
    assert result is not None
    return result


def test_point_intervals_are_optional_and_design_limited() -> None:
    """A root treatment never implies randomized assignment by itself."""
    interval = Mock()
    fitted = SimpleNamespace(effect=Mock(), effect_interval=interval)
    assert _point_fit(fitted, points=()).modifier_ci95 == ()
    refused = ((0.5, None),)
    assert _point_fit(fitted, design=None).modifier_ci95 == refused
    assert _point_fit(fitted, binary=False).modifier_ci95 == refused
    assert _point_fit(fitted, reversed_arms=True).modifier_ci95 == refused
    assert _point_fit(fitted, parent=True).modifier_ci95 == refused
    assert _point_fit(fitted, repeated=True).modifier_ci95 == refused
    interval.assert_not_called()


@pytest.mark.parametrize(
    "points",
    [
        (float("inf"),),
        (float("nan"),),
        (False,),
        (-0.0, 0.0),
        tuple(float(i) for i in range(17)),
    ],
)
def test_invalid_point_requests_fail_before_fit(
    points: tuple[float, ...],
) -> None:
    with pytest.raises(ValueError, match="interval_modifiers"):
        _point_fit(object(), points=points)


@pytest.mark.parametrize(
    "failure",
    [
        RuntimeError(),
        (np.array([np.nan]), np.array([3.0])),
        (np.ma.array([0.0], mask=True), np.array([3.0])),
        (np.array([0.0, 1.0]), np.array([3.0])),
        (np.array([[[0.0]]]), np.array([3.0])),
        (np.array([3.0]), np.array([0.0])),
        (np.array([1.0]), np.array([3.0])),
    ],
)
def test_point_refusals_are_local_and_preserve_order(failure: object) -> None:
    """Only supported points reach EconML, each with its own unit contrast."""
    requests: list[tuple[float, int, int, float]] = []

    def interval(
        values: np.ndarray[tuple[int, ...], np.dtype[np.float64]],
        *,
        T0: int,
        T1: int,
        alpha: float,
    ) -> object:
        if values.shape != (1, 1):
            raise ValueError("Unexpected point axes")
        requests.append((float(values.item()), T0, T1, alpha))
        if len(requests) == 1:
            if isinstance(failure, Exception):
                raise failure
            return failure
        return np.array([0.0]), np.array([1.0])

    fitted = SimpleNamespace(
        effect=Mock(side_effect=[np.array([1.5]), np.array([0.5])]),
        effect_interval=interval,
    )
    result = _point_fit(fitted, points=(0.5, -1.5, -0.5, 1.75))
    assert result.modifier_ci95 == (
        (0.5, None),
        (-1.5, None),
        (-0.5, (0.0, 1.0)),
        (1.75, None),
    )
    assert requests == [(0.5, 0, 1, 0.05), (-0.5, 0, 1, 0.05)]


def test_point_prediction_must_match_the_fitted_effect_surface() -> None:
    """A self-consistent interval for a different conditional effect fails."""
    fitted = SimpleNamespace(
        effect=Mock(return_value=np.array([2.0])),
        effect_interval=Mock(return_value=(np.array([1.0]), np.array([3.0]))),
    )
    assert _point_fit(fitted).modifier_ci95 == ((0.5, None),)


@pytest.mark.parametrize(
    ("bounds", "mean", "predictions", "p", "expected"),
    [
        ((1.0, 3.0), 2.0, [1, 2, 3], 0.03, (1.0, 3.0)),
        (
            (np.array([1.0]), np.array([3.0])),
            np.array([2.0]),
            [[1], [2], [3]],
            RuntimeError(),
            (1.0, 3.0),
        ),
        (RuntimeError(), 2.0, [1, 2, 3], 0.03, None),
    ],
)
def test_independent_observed_mean_evidence(
    embedding_frame: pd.DataFrame,
    bounds: object,
    mean: object,
    predictions: object,
    p: float | RuntimeError,
    expected: tuple[float, float] | None,
) -> None:
    """An unavailable statistic cannot erase another or change the estimate."""
    interval = Mock(return_value=bounds)
    if isinstance(bounds, RuntimeError):
        interval.side_effect = bounds
    probability = Mock(return_value=p)
    if isinstance(p, RuntimeError):
        probability.side_effect = p
    inference = SimpleNamespace(
        pred=np.asarray(predictions, dtype=np.float64),
        mean_point=mean,
        conf_int_mean=interval,
        pvalue=probability,
    )
    result = _estimate_with_inference(embedding_frame, inference)
    assert result.observed_mean_ci95 == expected
    assert result.p_value == (p if isinstance(p, float) else None)
    if expected is not None:
        interval.assert_called_once_with(alpha=0.05)


@pytest.mark.parametrize(
    ("mean", "predictions"),
    [
        (2.0, np.array([3.0, 2.0, 1.0])),
        (2.0, np.array([[1.0, 2.0, 3.0]])),
        (2.0, np.array([1.0, np.nan, 3.0])),
        (2.0, np.ma.array([1.0, 2.0, 3.0], mask=True)),
        (2.1, np.array([1.0, 2.0, 3.0])),
        (np.array([2.0, 2.0]), np.array([1.0, 2.0, 3.0])),
        (np.nan, np.array([1.0, 2.0, 3.0])),
    ],
)
@pytest.mark.parametrize("with_interval", [False, True])
def test_substituted_mean_invalidates_both_statistics(
    embedding_frame: pd.DataFrame,
    mean: object,
    predictions: object,
    with_interval: bool,
) -> None:
    """A shared target mismatch disqualifies even a p-only report."""
    inference = SimpleNamespace(
        pred=predictions, mean_point=mean, pvalue=Mock(return_value=0.03)
    )
    if with_interval:
        inference.conf_int_mean = Mock(return_value=(1.0, 3.0))
    result = _estimate_with_inference(embedding_frame, inference)
    assert result.p_value is None
    assert result.observed_mean_ci95 is None


def _estimate_with_inference(
    frame: pd.DataFrame, inference: object
) -> HeterogeneousEstimateResult:
    infer = Mock(return_value=inference)
    wrapper = SimpleNamespace(
        effect=Mock(return_value=np.array([1.0, 2.0, 3.0])),
        estimator=SimpleNamespace(ate_inference=infer),
    )
    with patch(
        "amarth.estimation.heterogeneous.CausalModel",
        return_value=_causal_model(SimpleNamespace(estimator=wrapper)),
    ):
        result = _fit_scalar(
            EmbeddingConfounderEstimator(refutation_simulations=0),
            frame,
            contrast=(2.0, 0.0),
        )
    infer.assert_called_once()
    assert result is not None
    assert result.ate == 2.0
    return result


@pytest.mark.parametrize(
    "bounds",
    [
        None,
        (1.0,),
        (1.0, 3.0, 4.0),
        (np.nan, 3.0),
        (1.0, np.inf),
        (3.0, 1.0),
        (3.0, 4.0),
        (True, 3.0),
        ("1", 3.0),
        (np.ma.array([1.0], mask=True), 3.0),
        (np.array([1.0, 1.0]), 3.0),
        (np.array([[1.0]]), 3.0),
    ],
)
def test_invalid_observed_mean_interval_keeps_p_value(
    embedding_frame: pd.DataFrame, bounds: object
) -> None:
    """Reject malformed bounds without substituting a pointwise interval."""
    inference = SimpleNamespace(
        pred=np.array([1.0, 2.0, 3.0]),
        mean_point=2.0,
        conf_int_mean=Mock(return_value=bounds),
        pvalue=Mock(return_value=0.03),
    )
    result = _estimate_with_inference(embedding_frame, inference)
    assert result.observed_mean_ci95 is None
    assert result.p_value == 0.03


def test_binary_dml_distinguishes_supported_and_missing_arms() -> None:
    """Run DoWhy and LinearDML on a balanced two-stratum randomized design."""
    rng = np.random.default_rng(349)
    prior = np.repeat([0.0, 1.0], 512)
    treatment = np.concatenate(
        [rng.permutation(np.repeat([0, 1], 256)) for _ in range(2)]
    )
    outcome = prior + treatment * (2.0 + 3.0 * prior) + rng.normal(0, 0.1, 1024)
    frame = pd.DataFrame(
        {"prior": prior, "treatment": treatment, "outcome": outcome}
    )
    estimator = EmbeddingConfounderEstimator(
        discrete_treatment=True, refutation_simulations=0
    )
    result = _fit_scalar(estimator, frame)
    assert result is not None
    assert result.ate == pytest.approx(3.5, abs=0.15)
    assert result.modifier_slope == pytest.approx(3.0, abs=0.2)

    # Both arms still occur marginally after removing one assignment cell.
    incomplete = frame.query("prior == 0 or treatment == 0")
    assert len(incomplete) == 768
    with pytest.raises(UnsupportedTreatmentContrast, match="modifier_support"):
        _fit_scalar(estimator, incomplete)
    with pytest.raises(UnsupportedTreatmentContrast):
        _fit_scalar(estimator, frame, contrast=(0.0, 0.5))


@pytest.mark.parametrize("simulations", [0, 3])
def test_heterogeneous_estimator_fits_the_pinned_econml_backend(
    simulations: int,
) -> None:
    """Exercises the real DML backend on a reproducible continuous treatment."""
    generator = np.random.default_rng(108)
    confounder = generator.normal(size=512)
    treatment = 0.4 * confounder + generator.normal(size=512)
    outcome = (
        1.5 * treatment + confounder + generator.normal(scale=0.25, size=512)
    )
    frame = pd.DataFrame(
        {
            "prior": confounder,
            "treatment": treatment,
            "outcome": outcome,
        }
    )

    sample = pd.DataFrame.sample
    subsets: list[pd.Index[int]] = []

    def capture(
        data: pd.DataFrame, *, frac: float, random_state: np.random.RandomState
    ) -> pd.DataFrame:
        before = np.random.get_state()
        subset = sample(data, frac=frac, random_state=random_state)
        np.testing.assert_equal(np.random.get_state(), before)
        subsets.append(subset.index)
        return subset

    with patch.object(pd.DataFrame, "sample", new=capture):
        result = _fit_scalar(
            EmbeddingConfounderEstimator(refutation_simulations=simulations),
            frame,
        )

    expected = np.random.RandomState(0)
    assert len(subsets) == simulations
    for indices in subsets:
        replay = frame.sample(frac=0.8, random_state=expected)
        assert indices.equals(replay.index)
    if simulations:
        assert not subsets[0].sort_values().equals(subsets[1].sort_values())

    assert result is not None
    assert result.ate == pytest.approx(1.5, abs=0.3)
    assert result.p_value is not None
    assert result.p_value < 0.05
    assert result.refutation is not None
    assert result.refutation.method == "data_subset_refuter"
    if simulations:
        probability = result.refutation.p_value
        assert probability is not None
        assert result.refutation_passed == (probability > 0.05)
    else:
        assert result.refutation.status == "not_run"
        assert not result.refutation_passed


def test_embedding_boundary_rejects_an_existing_feature_column(
    embedding_frame: pd.DataFrame,
) -> None:
    """Prevents a generated confounder from masking a pre-existing feature."""
    frame = embedding_frame.assign(embedding_0=[1.0, 2.0, 3.0])
    with (
        patch("amarth.estimation.heterogeneous.CausalModel") as model,
        pytest.raises(
            ValueError, match="embedding features overlap existing columns"
        ),
    ):
        EmbeddingConfounderEstimator().prepare_embeddings(frame, "embedding")

    model.assert_not_called()


@pytest.mark.parametrize(
    ("projection", "error", "message"),
    [
        ([[0.0], [1.0], [2.0]], TypeError, "invalid embedding projection"),
        (np.zeros((3, 2)), ValueError, "invalid embedding projection shape"),
    ],
)
def test_embedding_boundary_rejects_invalid_projection(
    embedding_frame: pd.DataFrame,
    projection: object,
    error: type[Exception],
    message: str,
) -> None:
    """Checks the type and shape returned by the optional PCA reducer."""
    projector = Mock(fit_transform=Mock(return_value=projection))
    with (
        patch("amarth.estimation.heterogeneous.PCA", return_value=projector),
        patch("amarth.estimation.heterogeneous.CausalModel") as model,
        pytest.raises(error, match=message),
    ):
        EmbeddingConfounderEstimator(
            max_embedding_components=1
        ).prepare_embeddings(embedding_frame, "embedding")

    model.assert_not_called()


def test_unpack_embeddings_preserves_index_and_removes_vector_column(
    embedding_frame: pd.DataFrame,
) -> None:
    """Expands vectors into stable scalar features without changing row identity."""
    frame = embedding_frame.set_axis([10, 20, 30])
    unpacked, names = EmbeddingConfounderEstimator().prepare_embeddings(
        frame, "embedding"
    )

    assert names == ["embedding_0", "embedding_1"]
    assert list(unpacked.index) == [10, 20, 30]
    assert "embedding" not in unpacked
    np.testing.assert_allclose(
        unpacked[names].to_numpy(), [[0.1, 0.2], [0.2, 0.4], [0.3, 0.6]]
    )


def test_unpack_embeddings_caps_high_dimensional_vectors() -> None:
    """Bound descriptive dimensionality independently of causal admission."""
    generator = np.random.default_rng(7)
    matrix = generator.normal(size=(40, 32))
    frame = pd.DataFrame(
        {
            "embedding": list(matrix),
            "treatment": generator.normal(size=40),
            "outcome": generator.normal(size=40),
        }
    )

    unpacked, names = EmbeddingConfounderEstimator(
        max_embedding_components=8
    ).prepare_embeddings(frame, "embedding")

    assert len(names) == 8
    assert unpacked[names].shape == (40, 8)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"max_embedding_components": 0}, "max_embedding_components"),
        ({"refutation_simulations": -1}, "refutation_simulations"),
        ({"n_jobs": 0}, "n_jobs"),
    ],
)
def test_heterogeneous_estimator_rejects_unbounded_configuration(
    kwargs: _HeterogeneousBudget, message: str
) -> None:
    """Rejects resource settings that cannot produce bounded execution."""
    with pytest.raises(ValueError, match=message):
        EmbeddingConfounderEstimator(**kwargs)


if __name__ == "__main__":
    # Anchor importlib names below the repository's platform directory.
    options = [
        __file__,
        "--import-mode=importlib",
        "--rootdir",
        str(Path(__file__).parent),
    ]
    raise SystemExit(pytest.main(options))
