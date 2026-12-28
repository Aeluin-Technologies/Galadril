"""Heterogeneous treatment effect estimation using DoWhy and EconML.

DoWhy identifies adjustment on the declared DAG. LinearDML models a
declared pre-treatment scalar modifier. Vector preparation is descriptive.
"""

from __future__ import annotations

import warnings
from collections.abc import Buffer, Hashable, Sequence
from dataclasses import dataclass
from math import isclose, isfinite
from time import perf_counter
from typing import Literal, Protocol, TypedDict, TypeIs, runtime_checkable

import lightgbm as lgb
import networkx as nx
import numpy as np
import pandas as pd
from amarth.estimation import dml_intervals
from amarth.estimation.dowhy import RefutationEvidence, refutation_options
from dowhy import CausalModel
from sklearn.decomposition import PCA
from sklearn.exceptions import DataConversionWarning
from structlog.stdlib import get_logger

warnings.filterwarnings(action="ignore", category=DataConversionWarning)
warnings.filterwarnings(
    action="ignore",
    category=UserWarning,
    message="X does not have valid feature names",
)
warnings.filterwarnings(
    "ignore", message="Co-variance matrix is underdetermined.*"
)

type _EmbeddingMatrix = np.ndarray[tuple[int, ...], np.dtype[np.float64]]


class _EmbeddingProjector(Protocol):
    """Narrow sklearn PCA to the operation needed by the estimator."""

    def fit_transform(self, vectors: _EmbeddingMatrix, /) -> object:
        """Fits and projects numeric vectors."""
        ...


class _DmlModel(Protocol):
    """The DoWhy operations used by the heterogeneous estimator."""

    def identify_effect(
        self, *, proceed_when_unidentifiable: bool
    ) -> object: ...

    def estimate_effect(
        self,
        estimand: object,
        /,
        *,
        method_name: str,
        method_params: dict[str, object],
        effect_modifiers: list[str],
    ) -> object: ...

    def refute_estimate(
        self,
        estimand: object,
        estimate: object,
        /,
        *,
        method_name: str,
        subset_fraction: float,
        num_simulations: int,
        random_state: np.random.RandomState,
        n_jobs: int,
    ) -> object: ...


@runtime_checkable
class _BackdoorEstimand(Protocol):
    def get_backdoor_variables(self) -> object: ...


@runtime_checkable
class _WithEstimator(Protocol):
    @property
    def estimator(self) -> object: ...


@runtime_checkable
class _PredictsEffects(Protocol):
    def effect(self, modifiers: pd.DataFrame, /) -> object: ...


@runtime_checkable
class _InfersAte(Protocol):
    def ate_inference(
        self, modifiers: _EmbeddingMatrix, /, *, T0: int, T1: int
    ) -> object: ...


@runtime_checkable
class _ReportsPredictions(Protocol):
    @property
    def pred(self) -> object: ...


@runtime_checkable
class _ReportsMean(Protocol):
    @property
    def mean_point(self) -> object: ...


@runtime_checkable
class _ReportsMeanInterval(Protocol):
    def conf_int_mean(self, *, alpha: float) -> object: ...


@runtime_checkable
class _ReportsPValue(Protocol):
    def pvalue(self) -> object: ...


logger = get_logger(__name__)


@dataclass
class HeterogeneousEstimateResult:
    """LinearDML effects per unit of treatment.

    observed_mean_ci95 is EconML's nominal 95% confidence interval for
    the equally weighted mean conditional effect at the observed modifiers.
    It conditions on these rows and excludes population sampling of X.
    It does not bound individual effects or certify overlap, independent
    units, identification or empirical coverage. Missing evidence is None.
    modifier_ci95 preserves request order and refusals for separate nominal
    95% pointwise conditional effects. These are neither simultaneous bands
    nor prediction intervals for individual outcomes.
    """

    treatment: str
    outcome: str
    ate: float
    cate_std: float
    refutation_passed: bool
    summary: str
    p_value: float | None
    modifier_slope: float | None = None
    refutation: RefutationEvidence | None = None
    observed_mean_ci95: tuple[float, float] | None = None
    modifier_ci95: dml_intervals.PointIntervals = ()


class _LightGbmNuisanceOptions(TypedDict):
    """Tree and thread limits shared by the DML nuisance estimators."""

    n_estimators: int
    max_depth: int
    num_leaves: int
    min_child_samples: int
    learning_rate: float
    n_jobs: int
    verbose: int


class UnsupportedTreatmentContrast(ValueError):
    """The projected observations contradict the requested support profile."""

    def __init__(self, *, modifier_only: bool) -> None:
        self.reason = (
            "outside_modifier_support"
            if modifier_only
            else "outside_adjustment_support"
        )
        super().__init__(self.reason)


class EmbeddingConfounderEstimator:
    """Estimate heterogeneous effects with explicitly declared scalar roles."""

    __slots__ = (
        "discrete_treatment",
        "max_embedding_components",
        "n_jobs",
        "refutation_simulations",
    )

    def __init__(
        self,
        discrete_treatment: bool = False,
        *,
        max_embedding_components: int = 16,
        refutation_simulations: int = 5,
        n_jobs: int = 1,
    ) -> None:
        """Initializes the HTE estimator.

        Args:
            discrete_treatment: Require binary treatment coded as 0 and 1.
            max_embedding_components: Maximum PCA dimensions passed to DML.
            refutation_simulations: Bounded DoWhy subset refits; zero disables.
            n_jobs: Thread limit for LightGBM. DoWhy draws subsets serially
                from a fresh local stream for each estimate.

        Raises:
            ValueError: If a resource bound is invalid.
        """
        if max_embedding_components < 1:
            raise ValueError("max_embedding_components must be positive")
        if refutation_simulations < 0:
            raise ValueError("refutation_simulations must be non-negative")
        if n_jobs < 1:
            raise ValueError("n_jobs must be positive")
        self.discrete_treatment = discrete_treatment
        self.max_embedding_components = max_embedding_components
        self.refutation_simulations = refutation_simulations
        self.n_jobs = n_jobs

    def estimate_effect(
        self,
        df: pd.DataFrame,
        treatment: str,
        outcome: str,
        embedding_col: str | None = None,
        dag: nx.DiGraph[Hashable] | None = None,
        *,
        pre_treatment_modifier: str | None = None,
        contrast: tuple[float, float] = (0.0, 1.0),
        interval_modifiers: tuple[float, ...] = (),
        interval_design: Literal["randomized_binary"] | None = None,
    ) -> HeterogeneousEstimateResult | None:
        """Fit LinearDML conditional on the supplied pre-treatment modifier.

        The caller supplies a fully observed causal DAG and asserts that the
        scalar modifier was measured before treatment. DoWhy selects adjustment
        variables. A modifier may have both roles only under that hypothesis.
        The requested control and intervention constrain empirical support.
        The fitted linear effect is still per unit of treatment. The caller
        scales that effect once by the signed change in treatment.
        Return None if identification or conditional adjustment fails.

        interval_modifiers requests up to 16 distinct finite floats. Point
        intervals require interval_design="randomized_binary", an explicit
        caller assertion of independent randomized 0-to-1 assignment with
        overlap on the requested domain. Treatment must be a root with no
        additional adjustment. Repeated levels must occur in both arms.
        For distinct continuous observations, overlapping arm ranges prevent
        outer extrapolation but cannot detect interior gaps or prove overlap.

        Raises:
            UnsupportedTreatmentContrast: The observed treatment range excludes
                an endpoint or discrete arms disagree with the binary profile.
            ValueError: A legacy embedding argument is supplied, roles are
                ambiguous, or the DAG and observed scalar data disagree.
        """
        dml_intervals.validate_points(interval_modifiers)
        if embedding_col is not None or not pre_treatment_modifier:
            raise ValueError(
                "DML requires an explicit pre-treatment scalar modifier"
            )
        modifier_name = pre_treatment_modifier
        graph = _observed_graph(df, dag, treatment, outcome, modifier_name)
        n_samples = len(df)
        modifiers = [modifier_name]
        model = _dml_model(df.copy(), treatment, outcome, graph, modifiers)

        try:
            identified_estimand = model.identify_effect(
                proceed_when_unidentifiable=False
            )
        except ValueError as e:
            logger.error("unidentifiable_effect", error_type=type(e).__name__)
            return None

        conditioning = _conditioning_set(
            identified_estimand, graph, treatment, outcome, modifier_name
        )
        if conditioning is None:
            return None
        _require_support(
            df,
            treatment,
            modifier_name,
            conditioning,
            contrast,
            binary=self.discrete_treatment,
        )

        model_y, model_t, cv_folds = self._build_nuisance_models(n_samples)

        logger.info(
            "fitting_dml_model_lgbm",
            treatment=treatment,
            outcome=outcome,
            cv_folds=cv_folds,
        )

        fit_started = perf_counter()
        estimate = model.estimate_effect(
            identified_estimand,
            method_name="backdoor.econml.dml.LinearDML",
            effect_modifiers=modifiers,
            method_params={
                "init_params": {
                    "model_y": model_y,
                    "model_t": model_t,
                    "discrete_treatment": self.discrete_treatment,
                    "linear_first_stages": False,
                    "cv": cv_folds,
                    "random_state": 0,
                    "use_ray": False,
                },
                "fit_params": {
                    "inference": "auto",
                },
            },
        )
        logger.info(
            "dml_model_fitted",
            elapsed_seconds=round(perf_counter() - fit_started, 3),
            samples=n_samples,
            dimensions=len(modifiers),
        )

        effect_modifiers = df.loc[:, modifiers]
        if not isinstance(estimate, _WithEstimator):
            raise TypeError("DoWhy returned an estimate without an estimator")
        estimator = estimate.estimator
        if not isinstance(estimator, _PredictsEffects):
            raise TypeError(
                "DoWhy returned an estimator without a treatment effect"
            )

        raw_effects = estimator.effect(effect_modifiers)
        if np.ma.isMaskedArray(raw_effects):
            raise ValueError(
                "LinearDML requires one finite effect per observation"
            )
        cates = _numerical_result(raw_effects)
        if (
            cates.shape not in ((n_samples,), (n_samples, 1))
            or not np.isfinite(cates).all()
        ):
            raise ValueError(
                "LinearDML requires one finite effect per observation"
            )
        cates = cates.ravel()
        modifier_slope: float | None = None
        modifier = effect_modifiers.to_numpy(dtype=np.float64).ravel()
        centered = modifier - modifier.mean()
        spread = float(centered @ centered)
        if spread > 0:
            modifier_slope = float(centered @ (cates - cates.mean()) / spread)
        ate = np.mean(cates)
        cate_std = np.std(cates)
        if (
            not np.isfinite(ate)
            or not np.isfinite(cate_std)
            or (modifier_slope is not None and not np.isfinite(modifier_slope))
        ):
            raise ValueError("LinearDML produced a non-finite summary")
        p_value, observed_mean_ci95 = _mean_inference(
            estimator, effect_modifiers, cates, float(ate)
        )

        pointwise: dml_intervals.PointIntervals = tuple(
            (point, None) for point in interval_modifiers
        )
        if (
            interval_modifiers
            and interval_design == "randomized_binary"
            and self.discrete_treatment
            and contrast == (0.0, 1.0)
            and graph.in_degree(treatment) == 0
            and conditioning == (modifier_name,)
            and modifier_slope is not None
            and isinstance(estimator, _WithEstimator)
        ):
            try:
                pointwise = dml_intervals.point_intervals(
                    estimator.estimator,
                    interval_modifiers,
                    modifier=modifier,
                    treatment=df.loc[:, [treatment]]
                    .to_numpy(dtype=np.float64)
                    .ravel(),
                    ate=float(ate),
                    slope=modifier_slope,
                    repeated=not df[modifier_name].is_unique,
                )
            except Exception as error:
                logger.warning(
                    "failed_to_access_point_provider",
                    error_type=type(error).__name__,
                )

        refutation = RefutationEvidence("data_subset_refuter")
        if self.refutation_simulations > 0:
            refute_started = perf_counter()
            refute = model.refute_estimate(
                identified_estimand,
                estimate,
                method_name=refutation.method,
                subset_fraction=0.8,
                num_simulations=self.refutation_simulations,
                **refutation_options(),
            )
            refutation = RefutationEvidence.from_dowhy(
                refute,
                method=refutation.method,
                ate=float(ate),
                simulations=self.refutation_simulations,
            )
            logger.info(
                "dml_refutation_completed",
                elapsed_seconds=round(perf_counter() - refute_started, 3),
                simulations=self.refutation_simulations,
            )

        return HeterogeneousEstimateResult(
            treatment=treatment,
            outcome=outcome,
            ate=float(ate),
            cate_std=float(cate_std),
            modifier_slope=modifier_slope,
            refutation_passed=refutation.passed,
            refutation=refutation,
            summary=str(estimate),
            p_value=p_value,
            observed_mean_ci95=observed_mean_ci95,
            modifier_ci95=pointwise,
        )

    def _build_nuisance_models(
        self, n_samples: int
    ) -> tuple[
        lgb.LGBMRegressor,
        lgb.LGBMRegressor | lgb.LGBMClassifier,
        int,
    ]:
        """Bound tree complexity and choose the number of cross-fitting folds.

        These resource limits cannot establish nuisance convergence rates,
        independence across folds or finite-sample coverage.
        """
        cv_folds = 2 if n_samples < 5000 else 3

        if n_samples < 500:
            max_depth = 2
            n_estimators = 24
        elif n_samples < 5000:
            max_depth = 3
            n_estimators = 32
        elif n_samples < 50000:
            max_depth = 4
            n_estimators = 64
        else:
            max_depth = 5
            n_estimators = 96

        min_child = int(min(500.0, max(20.0, n_samples * 0.02)))

        lgb_params: _LightGbmNuisanceOptions = {
            "n_estimators": n_estimators,
            "max_depth": max_depth,
            "num_leaves": (2**max_depth) - 1,
            "min_child_samples": min_child,
            "learning_rate": 0.05,
            "n_jobs": self.n_jobs,
            "verbose": -1,
        }

        model_y = lgb.LGBMRegressor(**lgb_params)

        if self.discrete_treatment:
            model_t = lgb.LGBMClassifier(**lgb_params)
        else:
            model_t = lgb.LGBMRegressor(**lgb_params)

        return model_y, model_t, cv_folds

    def prepare_embeddings(
        self, df: pd.DataFrame, col_name: str
    ) -> tuple[pd.DataFrame, list[str]]:
        """Prepare features without assigning them a causal or adjustment role.

        PCA can discard confounding information. A projection does not
        inherit the causal role of its inputs.
        """
        column = df.get(col_name)
        if not isinstance(column, pd.Series):
            raise ValueError(
                "embedding column must identify exactly one column"
            )

        emb_matrix = _embedding_matrix(column.to_list())
        dimension = emb_matrix.shape[1]
        retained_dimensions = min(
            dimension,
            self.max_embedding_components,
            len(emb_matrix),
        )
        feature_names = [
            f"{col_name}_{index}" for index in range(retained_dimensions)
        ]
        if not df.columns.intersection(feature_names).empty:
            raise ValueError("embedding features overlap existing columns")

        if retained_dimensions < dimension:
            projector = PCA(
                n_components=retained_dimensions,
                svd_solver="randomized",
                random_state=0,
                copy=False,
            )
            emb_matrix = _project_embeddings(
                projector, emb_matrix, retained_dimensions
            )

        features = pd.DataFrame(
            emb_matrix, columns=feature_names, index=df.index
        )
        processed = pd.concat([df.drop(columns=[col_name]), features], axis=1)
        return processed, feature_names


def _embedding_matrix(
    values: Sequence[object],
) -> _EmbeddingMatrix:
    """Parses a non-empty matrix of finite, equally sized embedding vectors."""
    problem = "embeddings must be non-empty, finite vectors of equal width"
    try:
        matrix = np.asarray(values, dtype=np.float64)
    except (OverflowError, TypeError, ValueError) as error:
        raise ValueError(problem) from error
    if matrix.ndim != 2 or matrix.size == 0 or not np.isfinite(matrix).all():
        raise ValueError(problem)
    return matrix


def _project_embeddings(
    projector: _EmbeddingProjector, matrix: _EmbeddingMatrix, width: int
) -> _EmbeddingMatrix:
    """Checks the third-party projection's shape at the numeric boundary."""
    projected = projector.fit_transform(matrix)
    if not isinstance(projected, Buffer):
        raise TypeError("PCA returned an invalid embedding projection")
    result = np.asarray(memoryview(projected), dtype=np.float64)
    if result.shape != (len(matrix), width):
        raise ValueError("PCA returned an invalid embedding projection shape")
    return result


def _observed_graph(
    frame: pd.DataFrame,
    dag: nx.DiGraph[Hashable] | None,
    treatment: str,
    outcome: str,
    modifier: str,
) -> nx.DiGraph[Hashable]:
    """Require one observed scalar per node and a pre-treatment parent of Y."""
    roles = {treatment, outcome, modifier}
    if (
        dag is None
        or not nx.is_directed_acyclic_graph(dag)
        or dag.is_multigraph()
        or len(roles) != 3
        or not roles.issubset(dag)
        or not frame.columns.is_unique
        or set(frame.columns) != set(dag)
        or not all(isinstance(node, str) for node in dag)
        or any(
            data.get("status") == "conflict_dir"
            for _, _, data in dag.edges(data=True)
        )
    ):
        raise ValueError(
            "DML requires a complete observed DAG with distinct scalar roles"
        )
    if (
        not nx.has_path(dag, treatment, outcome)
        or not dag.has_edge(modifier, outcome)
        or nx.has_path(dag, treatment, modifier)
    ):
        raise ValueError(
            "DML requires a treatment path and a pre-treatment modifier"
        )
    if (
        frame.empty
        or frame.select_dtypes(exclude=[np.integer, np.floating]).shape[1]
        or not np.isfinite(frame.to_numpy(dtype=np.float64)).all()
    ):
        raise ValueError("DML requires finite observed scalar columns")
    return dag.copy()


def _is_adjustment(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


def _conditioning_set(
    estimand: object,
    dag: nx.DiGraph[Hashable],
    treatment: str,
    outcome: str,
    modifier: str,
) -> tuple[str, ...] | None:
    """Retain the adjustment actually checked with the modifier for this DAG."""
    if not isinstance(estimand, _BackdoorEstimand):
        return None
    adjustment = estimand.get_backdoor_variables()
    if not _is_adjustment(adjustment):
        return None
    conditioned = {modifier}
    for node in adjustment:
        if (
            not isinstance(node, str)
            or node not in dag
            or nx.has_path(dag, treatment, node)
        ):
            return None
        conditioned.add(node)
    backdoor = dag.copy()
    backdoor.remove_edges_from(list(backdoor.out_edges(treatment)))
    separators: set[Hashable] = set(conditioned)
    if not nx.is_d_separator(backdoor, {treatment}, {outcome}, separators):
        return None
    return tuple(sorted(conditioned))


def _require_support(
    frame: pd.DataFrame,
    treatment: str,
    modifier: str,
    conditioning: tuple[str, ...],
    contrast: tuple[float, float],
    *,
    binary: bool,
) -> None:
    """Reject range violations on the joint projection of repeated levels.

    A continuous column with entirely distinct measurements must not hide a
    violation on a repeated covariate. Keep singleton cells of repeated axes.
    This empirical no-extrapolation rule cannot certify population positivity.
    """
    control, intervention = contrast
    if (
        not isfinite(control)
        or not isfinite(intervention)
        or control == intervention
    ):
        raise ValueError("Invalid treatment contrast")
    low, high = sorted(contrast)
    doses = frame[treatment]
    # The discrete provider reports a single 0-to-1 effect. A third arm or
    # a gap between 0 and 2 would invalidate the unit contrast interpretation.
    if binary and (
        (low, high) != (0.0, 1.0) or not doses.isin([0.0, 1.0]).all()
    ):
        raise UnsupportedTreatmentContrast(modifier_only=False)
    if doses.min() > low or doses.max() < high:
        raise UnsupportedTreatmentContrast(modifier_only=False)
    levels = [name for name in conditioning if not frame[name].is_unique]
    if not levels:
        return
    strata = frame.groupby(levels, observed=True, sort=False)[treatment]
    if strata.min().max() > low or strata.max().min() < high:
        raise UnsupportedTreatmentContrast(modifier_only=levels == [modifier])


def _dml_model(
    data: pd.DataFrame,
    treatment: str,
    outcome: str,
    dag: nx.DiGraph[Hashable],
    modifiers: list[str],
) -> _DmlModel:
    """Binds the untyped DoWhy class to its DML operations."""
    return CausalModel(
        data=data,
        treatment=treatment,
        outcome=outcome,
        effect_modifiers=modifiers,
        graph=dag,
    )


def _numerical_result(value: object) -> _EmbeddingMatrix:
    """Reads a numeric EconML scalar or array without copying float64 arrays."""
    if isinstance(value, Buffer):
        return np.asarray(memoryview(value), dtype=np.float64)
    if isinstance(value, (float, int)):
        return np.asarray(value, dtype=np.float64)
    raise TypeError("EconML returned a non-numeric result")


def _mean_inference(
    estimator: _PredictsEffects,
    modifiers: pd.DataFrame,
    cates: _EmbeddingMatrix,
    ate: float,
) -> tuple[float | None, tuple[float, float] | None]:
    """Request the same unit contrast once and extract each field separately."""
    try:
        if not isinstance(estimator, _WithEstimator):
            raise TypeError("DoWhy did not expose the fitted EconML estimator")
        fitted = estimator.estimator
        if not isinstance(fitted, _InfersAte):
            raise TypeError("EconML did not expose ATE inference")
        inference = fitted.ate_inference(
            modifiers.to_numpy(dtype=np.float64, copy=False), T0=0, T1=1
        )
        # Legacy providers may expose only the test. Once a target is
        # reported it binds both statistics, even on a p-only response.
        has_predictions = isinstance(inference, _ReportsPredictions)
        has_mean = isinstance(inference, _ReportsMean)
        if not has_predictions and not has_mean:
            if isinstance(inference, _ReportsMeanInterval):
                return None, None
            return _inference_p_value(inference), None
        if not has_predictions or not has_mean:
            return None, None
        predictions = dml_intervals.floating_result(inference.pred)
        if predictions.shape not in ((cates.size,), (cates.size, 1)):
            return None, None
        if not np.allclose(predictions.ravel(), cates, rtol=0, atol=1e-10):
            return None, None
        mean = dml_intervals.scalar(inference.mean_point)
        if not isclose(mean, ate, rel_tol=0, abs_tol=1e-10):
            return None, None
    except Exception as error:
        logger.warning(
            "failed_to_extract_p_value", error_type=type(error).__name__
        )
        return None, None
    return _inference_p_value(inference), _mean_interval(inference, mean)


def _inference_p_value(inference: object) -> float | None:
    """Read the optional two-sided test independently of interval support."""
    try:
        if not isinstance(inference, _ReportsPValue):
            raise TypeError("EconML did not expose a p-value")
        # A scalar contrast cannot select one outcome from a vector. Check
        # the source type before coercion, which turns a boolean into 0 or 1.
        raw = inference.pvalue()
        if isinstance(raw, bool) or np.ma.isMaskedArray(raw):
            return None
        if isinstance(raw, Buffer) and memoryview(raw).format not in (
            "d",
            "f",
            "e",
        ):
            return None
        values = _numerical_result(raw)
        if values.size == 1:
            probability = float(values.item())
            if isfinite(probability) and 0.0 <= probability <= 1.0:
                return probability
    except Exception as error:
        logger.warning(
            "failed_to_extract_p_value", error_type=type(error).__name__
        )
    return None


def _mean_interval(
    inference: object, mean: float
) -> tuple[float, float] | None:
    """Extract optional interval evidence after checking the common target."""
    try:
        if not isinstance(inference, _ReportsMeanInterval):
            return None
        bounds = inference.conf_int_mean(alpha=0.05)
        return dml_intervals.checked_bounds(bounds, mean)
    except Exception as error:
        logger.warning(
            "failed_to_extract_mean_interval", error_type=type(error).__name__
        )
        return None
