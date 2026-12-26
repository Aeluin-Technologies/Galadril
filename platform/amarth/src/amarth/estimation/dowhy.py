"""Causal effect estimation using DoWhy."""

from __future__ import annotations

from collections.abc import Buffer, Hashable, Mapping
from dataclasses import dataclass
from math import isfinite
from typing import Literal, Protocol, TypedDict, TypeIs, runtime_checkable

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
        random_state: np.random.RandomState,
        n_jobs: int,
    ) -> object: ...


@runtime_checkable
class _Adjustment(Protocol):
    def get_adjustment_set(self) -> object: ...


def _names(value: object) -> TypeIs[list[object] | tuple[object, ...]]:
    return isinstance(value, (list, tuple))


def _adjustment(estimand: object) -> tuple[str, ...] | None:
    """Preserve the selected backdoor set, including an explicit empty set."""
    if not isinstance(estimand, _Adjustment):
        return None
    raw = estimand.get_adjustment_set()
    if not _names(raw):
        return None
    names = tuple(
        item for item in raw if isinstance(item, str) and item.strip()
    )
    return names if len(set(names)) == len(raw) else None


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
    def estimated_effect(self) -> object: ...

    @property
    def new_effect(self) -> object: ...

    @property
    def refutation_type(self) -> object: ...

    @property
    def refutation_result(self) -> object: ...


@runtime_checkable
class _ProbabilityMapping(Protocol):
    def get(self, name: str, /) -> object: ...


@runtime_checkable
class _IndexedBounds(Protocol):
    def __len__(self) -> int: ...
    def __getitem__(self, index: int, /) -> object: ...


logger = get_logger(__name__)


class _RefutationOptions(TypedDict):
    random_state: np.random.RandomState
    n_jobs: int


def refutation_options() -> _RefutationOptions:
    """Give each DoWhy 0.14 refutation an independent replayable stream.

    Subset refits pass the state straight to pandas, where an integer seed
    would restart each draw. Both refuters share the state across joblib
    tasks, so dispatch serially to avoid cloning it in worker processes.
    """
    return {"random_state": np.random.RandomState(0), "n_jobs": 1}


type RefutationStatus = Literal[
    "not_run", "indeterminate", "rejected", "not_rejected"
]
type RefutationMethod = Literal["random_common_cause", "data_subset_refuter"]
_REFUTATION_LABELS: dict[RefutationMethod, str] = {
    "random_common_cause": "Refute: Add a random common cause",
    "data_subset_refuter": "Refute: Use a subset of data",
}


def _is_refutation_test(value: object) -> TypeIs[dict[object, object]]:
    return isinstance(value, dict)


def _refutation_scalar(value: object) -> float | None:
    """DoWhy's two stability tests report scalar means and probabilities."""
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if isfinite(number) else None


@dataclass(frozen=True, slots=True)
class RefutationEvidence:
    """DoWhy 0.14 stability decision, separate from estimation significance.

    Both configured refuters compare the original estimate to refits. Their
    automatic test uses a normal approximation below 100 simulations and a
    bootstrap test otherwise. With few refits the estimated spread is
    unstable and these results serve only as an exploratory sensitivity
    check. Non-rejection does not establish causality.
    """

    method: RefutationMethod
    status: RefutationStatus = "not_run"
    p_value: float | None = None

    @property
    def passed(self) -> bool:
        """Expose the legacy flag only for an interpretable non-rejection."""
        return self.status == "not_rejected"

    @classmethod
    def from_dowhy(
        cls,
        result: object,
        *,
        method: RefutationMethod,
        ate: float,
        simulations: int,
    ) -> RefutationEvidence:
        """Check the method, tested effect and native decision at alpha 0.05."""
        unknown = cls(method, "indeterminate")
        # A single normal-reference draw necessarily has zero variance.
        if simulations < 2 or not isinstance(result, _Refutation):
            return unknown
        test = result.refutation_result
        if (
            not isinstance(result.refutation_type, str)
            or result.refutation_type != _REFUTATION_LABELS[method]
            or _refutation_scalar(result.estimated_effect) != ate
            or _refutation_scalar(result.new_effect) is None
            or not _is_refutation_test(test)
        ):
            return unknown
        probability = _refutation_scalar(test.get("p_value"))
        rejected = test.get("is_statistically_significant")
        if (
            probability is None
            or not 0 <= probability <= 1
            or not isinstance(rejected, (bool, np.bool_))
            or rejected != (probability <= _SIGNIFICANCE_LEVEL)
        ):
            return unknown
        return cls(
            method, "rejected" if rejected else "not_rejected", probability
        )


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
    refutation: RefutationEvidence | None = None
    adjustment: tuple[str, ...] | None = None


class DowhyEstimator:
    """Estimates the causal effect of a treatment on an outcome using DoWhy.

    Checks a copy of the supplied graph before asking DoWhy to identify,
    estimate and refute the effect. Graph revisions require separate review.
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
            strict_dag: Also reject edges marked with a direction conflict.
                Both modes reject cycles without removing any edge.
            refutation_simulations: Bounded random-confounder refits; zero disables.
            confidence_interval_simulations: Bounded bootstrap refits; zero
                disables confidence intervals to prevent implicit expensive work.
            n_jobs: Positive worker budget retained for compatibility.
                Refutation uses one worker even when this limit is higher.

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

        Raises:
            ValueError: The supplied graph contains a cycle, or strict mode
                encounters an edge marked with a direction conflict.
        """
        clean_dag = self._checked_copy(dag)

        if (
            treatment not in clean_dag
            or outcome not in clean_dag
            or not nx.has_path(clean_dag, treatment, outcome)
        ):
            logger.info("no_causal_path", treatment=treatment, outcome=outcome)
            return None

        edge_status = (
            _edge_status(clean_dag.edges[treatment, outcome])
            if clean_dag.has_edge(treatment, outcome)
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

        refutation = RefutationEvidence("random_common_cause")
        if self.refutation_simulations > 0:
            refute = model.refute_estimate(
                identified_estimand,
                estimate,
                method_name=refutation.method,
                num_simulations=self.refutation_simulations,
                **refutation_options(),
            )
            refutation = RefutationEvidence.from_dowhy(
                refute,
                method=refutation.method,
                ate=ate,
                simulations=self.refutation_simulations,
            )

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
            refutation_passed=refutation.passed,
            refutation=refutation,
            adjustment=(
                _adjustment(identified_estimand)
                if method_name.startswith("backdoor.")
                else None
            ),
            method_name=method_name,
            summary=str(estimate),
            p_value=p_value,
            stderr=stderr,
            ci_lower=ci_lower,
            ci_upper=ci_upper,
        )

    def _checked_copy[Node: Hashable](
        self, dag: nx.DiGraph[Node]
    ) -> nx.DiGraph[Node]:
        """Validate the entire graph before identification or path selection."""
        candidate = dag.copy()
        if not nx.is_directed_acyclic_graph(candidate):
            raise ValueError("DoWhy estimation requires a graph without cycles")
        if self.strict_dag and any(
            data.get("status") == "conflict_dir"
            for _, _, data in candidate.edges(data=True)
        ):
            raise ValueError(
                "DoWhy estimation requires resolved edge directions"
            )
        return candidate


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
