"""Causal effect estimation using DoWhy."""

from __future__ import annotations

from collections.abc import Buffer, Hashable, Iterable, Mapping
from dataclasses import dataclass
from math import isfinite
from typing import Protocol, TypeIs, runtime_checkable

import networkx as nx
import numpy as np
import pandas as pd
from dowhy import CausalModel
from structlog.stdlib import get_logger

_SIGNIFICANCE_LEVEL = 0.05


class _Model(Protocol):
    """The scalar estimation and refutation operations supplied by DoWhy."""

    def identify_effect(
        self, *, proceed_when_unidentifiable: bool
    ) -> object: ...

    def estimate_effect(
        self, estimand: object, /, *, method_name: str, test_significance: bool
    ) -> object: ...

    def refute_estimate(
        self,
        estimand: object,
        effect: object,
        /,
        *,
        method_name: str,
        num_simulations: int,
        random_state: int,
        n_jobs: int,
    ) -> object: ...


@runtime_checkable
class _EffectValue(Protocol):
    @property
    def value(self) -> object: ...


@runtime_checkable
class _EffectProbability(Protocol):
    @property
    def p_value(self) -> object: ...


@runtime_checkable
class _EffectError(Protocol):
    @property
    def stderr(self) -> object: ...


@runtime_checkable
class _Significance(Protocol):
    def test_stat_significance(self) -> object: ...


@runtime_checkable
class _ConfidenceInterval(Protocol):
    def get_confidence_intervals(
        self, *, method: str, num_simulations: int
    ) -> object: ...


@runtime_checkable
class _Refutation(Protocol):
    @property
    def new_effect(self) -> object: ...


@runtime_checkable
class _ProbabilityMapping(Protocol):
    def get(self, name: str, /) -> object: ...


@runtime_checkable
class _IndexedBounds(Protocol):
    def __len__(self) -> int: ...
    def __getitem__(self, index: int, /) -> object: ...


class _DirectedCycleFinder(Protocol):
    def __call__[Node: Hashable](
        self, graph: nx.DiGraph[Node], /
    ) -> Iterable[tuple[Node, Node]]: ...


logger = get_logger(__name__)


@dataclass
class CausalEstimateResult:
    """Container for the results of a DoWhy causal estimation."""

    treatment: str
    outcome: str
    ate: float
    edge_status: str
    is_significant: bool
    refutation_passed: bool
    method_name: str
    summary: str
    p_value: float | None
    stderr: float | None
    ci_lower: float | None
    ci_upper: float | None


class DowhyEstimator:
    """Estimates the causal effect of a treatment on an outcome using DoWhy.

    Acts as a bridge: sanitizes the discovered NetworkX DAG, initializes DoWhy,
    identifies the estimand, estimates the effect, and refutes the model.
    """

    __slots__ = (
        "confidence_interval_simulations",
        "n_jobs",
        "refutation_simulations",
        "strict_dag",
    )

    def __init__(
        self,
        strict_dag: bool = True,
        *,
        refutation_simulations: int = 5,
        confidence_interval_simulations: int = 0,
        n_jobs: int = 1,
    ) -> None:
        """Initializes the DoWhy bridge.

        Args:
            strict_dag: If True, aggressively prunes uncertain edges to ensure
                        the graph is a DAG before passing it to DoWhy.
            refutation_simulations: Bounded random-confounder refits; zero disables.
            confidence_interval_simulations: Bounded bootstrap refits; zero
                disables confidence intervals to prevent implicit expensive work.
            n_jobs: Worker limit for DoWhy refutation.

        Raises:
            ValueError: If a resource bound is invalid.
        """
        if refutation_simulations < 0:
            raise ValueError("refutation_simulations must be non-negative")
        if confidence_interval_simulations < 0:
            raise ValueError(
                "confidence_interval_simulations must be non-negative"
            )
        if n_jobs < 1:
            raise ValueError("n_jobs must be positive")
        self.strict_dag = strict_dag
        self.refutation_simulations = refutation_simulations
        self.confidence_interval_simulations = confidence_interval_simulations
        self.n_jobs = n_jobs

    def estimate_effect(
        self,
        df: pd.DataFrame,
        dag: nx.DiGraph[Hashable],
        treatment: str,
        outcome: str,
        method_name: str = "backdoor.linear_regression",
    ) -> CausalEstimateResult | None:
        """Estimates the ATE of treatment on outcome.

        Args:
            df: Input dataset.
            dag: A causal graph whose node keys are dataframe column labels.
            treatment: The name of the intervention variable.
            outcome: The name of the target variable.
            method_name: The DoWhy estimation method to use.

        Returns:
            A causal estimate when the graph and observations support one.
            Statistical significance requires a valid reported probability
            below 0.05 or an explicit boolean result.
        """
        clean_dag = self._sanitize_graph(dag)

        if (
            treatment not in clean_dag
            or outcome not in clean_dag
            or not nx.has_path(clean_dag, treatment, outcome)
        ):
            logger.info("no_causal_path", treatment=treatment, outcome=outcome)
            return None

        edge_status = (
            _edge_status(dag.edges[treatment, outcome])
            if dag.has_edge(treatment, outcome)
            else "indirect"
        )
        model = _causal_model(df, treatment, outcome, clean_dag)

        try:
            identified_estimand = model.identify_effect(
                proceed_when_unidentifiable=False
            )
        except ValueError as e:
            logger.warning("unidentifiable_effect", error_type=type(e).__name__)
            return None

        estimate = model.estimate_effect(
            identified_estimand, method_name=method_name, test_significance=True
        )

        if not isinstance(estimate, _EffectValue) or estimate.value is None:
            return None
        ate = _number(estimate.value)
        if ate is None:
            raise ValueError("DoWhy returned a non-finite or non-scalar effect")

        refutation_passed = False
        if self.refutation_simulations > 0:
            refute = model.refute_estimate(
                identified_estimand,
                estimate,
                method_name="random_common_cause",
                num_simulations=self.refutation_simulations,
                random_state=0,
                n_jobs=self.n_jobs,
            )
            if not isinstance(refute, _Refutation):
                raise TypeError("DoWhy did not return a refutation result")
            refutation_passed = _number(refute.new_effect) is not None

        p_value, significant = _significance(estimate)
        stderr = (
            _number(estimate.stderr)
            if isinstance(estimate, _EffectError)
            else None
        )
        interval = _confidence_interval(
            estimate, self.confidence_interval_simulations
        )
        ci_lower, ci_upper = (None, None) if interval is None else interval

        return CausalEstimateResult(
            treatment=treatment,
            outcome=outcome,
            ate=ate,
            edge_status=edge_status,
            is_significant=significant,
            refutation_passed=refutation_passed,
            method_name=method_name,
            summary=str(estimate),
            p_value=p_value,
            stderr=stderr,
            ci_lower=ci_lower,
            ci_upper=ci_upper,
        )

    def _sanitize_graph[Node: Hashable](
        self, dag: nx.DiGraph[Node]
    ) -> nx.DiGraph[Node]:
        """Removes cycles and uncertain edges to satisfy DoWhy requirements."""
        clean_dag = dag.copy()

        if self.strict_dag:
            edges_to_remove = [
                (u, v)
                for u, v, d in clean_dag.edges(data=True)
                if d.get("status") == "conflict_dir"
            ]
            clean_dag.remove_edges_from(edges_to_remove)

        while not nx.is_directed_acyclic_graph(clean_dag):
            try:
                source, target = _weakest_cycle_edge(clean_dag)
                clean_dag.remove_edge(source, target)
                logger.debug("cycle_broken", removed_edge=(source, target))
            except nx.NetworkXNoCycle:
                break

        return clean_dag


def _causal_model(
    data: pd.DataFrame,
    treatment: str,
    outcome: str,
    graph: nx.DiGraph[Hashable],
) -> _Model:
    return CausalModel(
        data=data, treatment=treatment, outcome=outcome, graph=graph
    )


def _number(value: object) -> float | None:
    """Reads one finite scalar from Python or a single-value numerical buffer."""
    if isinstance(value, (float, int)) and not isinstance(value, bool):
        return float(value) if isfinite(value) else None
    if isinstance(value, Buffer):
        array = np.asarray(memoryview(value), dtype=np.float64)
        if array.size == 1:
            sample = next(array.flat)
            return float(sample) if isfinite(sample) else None
    return None


def _is_bound_sequence(value: object) -> TypeIs[_IndexedBounds]:
    return isinstance(value, (tuple, list))


def _bounds(value: object) -> tuple[float, float] | None:
    """Reads ordered scalar endpoints from the paired bounds used by DoWhy."""
    if isinstance(value, Buffer):
        array = np.asarray(memoryview(value), dtype=np.float64)
        if array.size == 2:
            lower, upper = array.flat
            if isfinite(lower) and isfinite(upper) and lower <= upper:
                return float(lower), float(upper)
    elif _is_bound_sequence(value) and len(value) == 2:
        lower_value, upper_value = _number(value[0]), _number(value[1])
        if (
            lower_value is not None
            and upper_value is not None
            and lower_value <= upper_value
        ):
            return lower_value, upper_value
    return None


def _probability(value: object) -> float | None:
    scalar = _number(value)
    if scalar is not None:
        return scalar if 0.0 <= scalar <= 1.0 else None

    bounds = _bounds(value)
    if bounds is not None and 0.0 <= bounds[0] <= bounds[1] <= 1.0:
        # Use the upper endpoint of DoWhy's bootstrap p-value range.
        return bounds[1]
    return None


def _significance(estimate: object) -> tuple[float | None, bool]:
    """Distinguishes significance from the presence of a DoWhy result mapping."""
    probability = (
        _probability(estimate.p_value)
        if isinstance(estimate, _EffectProbability)
        else None
    )
    if isinstance(estimate, _Significance):
        test = estimate.test_stat_significance()
        if isinstance(test, bool):
            return probability, test
        if isinstance(test, _ProbabilityMapping):
            probability = _probability(test.get("p_value"))
    return (
        probability,
        probability is not None and probability < _SIGNIFICANCE_LEVEL,
    )


def _confidence_interval(
    estimate: object, count: int
) -> tuple[float, float] | None:
    if count <= 0 or not isinstance(estimate, _ConfidenceInterval):
        return None
    try:
        return _bounds(
            estimate.get_confidence_intervals(
                method="bootstrap", num_simulations=count
            )
        )
    except Exception as error:
        logger.debug(
            "confidence_interval_unavailable", error_type=type(error).__name__
        )
        return None


def _edge_status(attributes: Mapping[str, object]) -> str:
    status = attributes.get("status")
    return status if isinstance(status, str) else "unknown"


def _edge_weight(attributes: Mapping[str, object]) -> float:
    weight = _number(attributes.get("weight", 1.0))
    if weight is None:
        raise ValueError("causal graph edge weight must be a finite scalar")
    return abs(weight)


def _weakest_cycle_edge[Node: Hashable](
    graph: nx.DiGraph[Node], find_cycle: _DirectedCycleFinder = nx.find_cycle
) -> tuple[Node, Node]:
    return min(
        find_cycle(graph), key=lambda edge: _edge_weight(graph.edges[edge])
    )
