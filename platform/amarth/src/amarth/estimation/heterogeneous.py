"""Heterogeneous treatment effect estimation using DoWhy and EconML.

Uses Double Machine Learning (DML) with LightGBM to handle high-dimensional
embeddings (e.g., pgvector) as confounders while avoiding statistical bias.
"""

from __future__ import annotations

import warnings
from collections.abc import Buffer, Hashable, Sequence
from dataclasses import dataclass
from math import isfinite
from time import perf_counter
from typing import Protocol, TypedDict, runtime_checkable

import lightgbm as lgb
import networkx as nx
import numpy as np
import pandas as pd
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
class _WithEstimator(Protocol):
    @property
    def estimator(self) -> object: ...


@runtime_checkable
class _PredictsEffects(Protocol):
    def effect(self, modifiers: pd.DataFrame, /) -> object: ...


@runtime_checkable
class _InfersAte(Protocol):
    def ate_inference(self, modifiers: _EmbeddingMatrix, /) -> object: ...


@runtime_checkable
class _ReportsPValue(Protocol):
    def pvalue(self) -> object: ...


logger = get_logger(__name__)


@dataclass
class HeterogeneousEstimateResult:
    """Container for Heterogeneous Causal Estimation results."""

    treatment: str
    outcome: str
    ate: float
    cate_std: float
    refutation_passed: bool
    summary: str
    p_value: float | None
    modifier_slope: float | None = None
    refutation: RefutationEvidence | None = None


class _LightGbmNuisanceOptions(TypedDict):
    """Tree and thread limits shared by the DML nuisance estimators."""

    n_estimators: int
    max_depth: int
    num_leaves: int
    min_child_samples: int
    learning_rate: float
    n_jobs: int
    verbose: int


class EmbeddingConfounderEstimator:
    """Estimates causal effects controlling for high-dimensional embeddings."""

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
            discrete_treatment: True if the treatment is categorical/boolean.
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
        embedding_col: str,
        dag: nx.DiGraph[Hashable] | None = None,
    ) -> HeterogeneousEstimateResult | None:
        """Estimates the causal effect controlling for the embedding vector.

        When a graph is provided, its node keys identify additional dataframe
        columns that may confound the treatment and outcome.

        Raises:
            ValueError: The embedding column is absent or ambiguous, the
                vectors are invalid, or the generated features overlap
                existing columns.
        """
        n_samples = len(df)
        df_processed, emb_feature_names = self._unpack_embeddings(
            df, embedding_col
        )

        logger.info(
            "embeddings_unpacked",
            dimensions=len(emb_feature_names),
            samples=n_samples,
        )

        confounders: set[Hashable] = set(emb_feature_names)
        if dag is not None:
            if treatment in dag:
                confounders.update(dag.predecessors(treatment))
            if outcome in dag:
                confounders.update(dag.predecessors(outcome))

            confounders.discard(treatment)
            confounders.discard(outcome)

            if treatment in dag:
                confounders = {
                    node
                    for node in confounders
                    if node not in dag or not nx.has_path(dag, treatment, node)
                }

        model = _dml_model(
            df_processed,
            treatment,
            outcome,
            sorted(confounders, key=str),
            emb_feature_names,
        )

        try:
            identified_estimand = model.identify_effect(
                proceed_when_unidentifiable=False
            )
        except ValueError as e:
            logger.error("unidentifiable_effect", error_type=type(e).__name__)
            return None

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
            dimensions=len(emb_feature_names),
        )

        effect_modifiers = df_processed.loc[:, emb_feature_names]
        if not isinstance(estimate, _WithEstimator):
            raise TypeError("DoWhy returned an estimate without an estimator")
        estimator = estimate.estimator
        if not isinstance(estimator, _PredictsEffects):
            raise TypeError(
                "DoWhy returned an estimator without a treatment effect"
            )

        cates = _numerical_result(estimator.effect(effect_modifiers))
        modifier_slope: float | None = None
        if len(emb_feature_names) == 1 and cates.size == len(effect_modifiers):
            modifier = effect_modifiers.to_numpy(dtype=np.float64).ravel()
            centered = modifier - modifier.mean()
            spread = float(centered @ centered)
            if spread > 0:
                modifier_slope = float(
                    centered @ (cates.ravel() - cates.mean()) / spread
                )
        ate = np.mean(cates)
        cate_std = np.std(cates)
        p_value = _inference_p_value(estimator, effect_modifiers)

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
        )

    def _build_nuisance_models(
        self, n_samples: int
    ) -> tuple[
        lgb.LGBMRegressor,
        lgb.LGBMRegressor | lgb.LGBMClassifier,
        int,
    ]:
        """Dynamically configures LightGBM models to prevent finite-sample bias.

        In Double ML, overfitting the nuisance models breaks Neyman Orthogonality.
        We strictly constrain tree complexity on smaller datasets and adjust
        cross-fitting folds.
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

        # Enforce minimum samples per leaf to prevent memorization of noise.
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

    def _unpack_embeddings(
        self, df: pd.DataFrame, col_name: str
    ) -> tuple[pd.DataFrame, list[str]]:
        """Expands validated embeddings into scalar columns with the same index."""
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


def _dml_model(
    data: pd.DataFrame,
    treatment: str,
    outcome: str,
    confounders: list[Hashable],
    modifiers: list[str],
) -> _DmlModel:
    """Binds the untyped DoWhy class to its DML operations."""
    return CausalModel(
        data=data,
        treatment=treatment,
        outcome=outcome,
        common_causes=confounders,
        effect_modifiers=modifiers,
        graph=None,
    )


def _numerical_result(value: object) -> _EmbeddingMatrix:
    """Reads a numeric EconML scalar or array without copying float64 arrays."""
    if isinstance(value, Buffer):
        return np.asarray(memoryview(value), dtype=np.float64)
    if isinstance(value, (float, int)):
        return np.asarray(value, dtype=np.float64)
    raise TypeError("EconML returned a non-numeric result")


def _inference_p_value(
    estimator: _PredictsEffects, modifiers: pd.DataFrame
) -> float | None:
    """Reads optional ATE inference while keeping third-party failures private."""
    try:
        if not isinstance(estimator, _WithEstimator):
            raise TypeError("DoWhy did not expose the fitted EconML estimator")
        fitted = estimator.estimator
        if not isinstance(fitted, _InfersAte):
            raise TypeError("EconML did not expose ATE inference")
        inference = fitted.ate_inference(
            modifiers.to_numpy(dtype=np.float64, copy=False)
        )
        if not isinstance(inference, _ReportsPValue):
            raise TypeError("EconML did not expose a p-value")
        raw_p = _numerical_result(inference.pvalue())
        first = next(raw_p.flat, None)
        if first is not None and isfinite(first):
            return min(1.0, max(0.0, float(first)))
    except Exception as error:
        logger.warning(
            "failed_to_extract_p_value", error_type=type(error).__name__
        )
    return None
