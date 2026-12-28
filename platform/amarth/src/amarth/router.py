"""Orchestrates multimodal, time-windowed causal inference for ESKG data."""

from __future__ import annotations

from collections.abc import Buffer, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from itertools import chain
from math import isfinite
from typing import (
    Protocol,
    SupportsFloat,
    SupportsIndex,
    SupportsInt,
    TypedDict,
)

import networkx as nx
import numpy as np
import pandas as pd
from pydantic import TypeAdapter
from sklearn.decomposition import PCA
from structlog.stdlib import get_logger

from amarth.discovery import DiscoveryMethod, discover_graph
from amarth.discovery.pcmci import PcmciDiscoverer
from amarth.estimation.dowhy import CausalEstimateResult, DowhyEstimator
from amarth.observations import (
    CausalLink,
    ObservationWindow,
    PcmciCell,
    PcmciWindow,
    WindowEvidence,
    prepare_observation_window,
    representative_window,
    require_pcmci_history,
)

type _EmbeddingMatrix = np.ndarray[tuple[int, ...], np.dtype[np.float64]]


class _EmbeddingProjector(Protocol):
    """The numerical operation used from the scikit-learn projector."""

    def fit_transform(self, values: _EmbeddingMatrix, /) -> object: ...


logger = get_logger(__name__)
_WINDOW_EVIDENCE = TypeAdapter(tuple[WindowEvidence, ...])


class _InferredParameters(TypedDict):
    window_size: str | None
    tau_max: int
    stability: float
    min_window_samples: int


class AnalysisMetadata(TypedDict):
    """Stable metadata shared by analysis callers and persistence."""

    samples_processed: int
    windows_analyzed: int | None
    is_temporal: bool
    used_embeddings: bool
    embedding_columns: tuple[str, ...]
    target_outcome: str
    sampling_interval_seconds: float
    counterfactual_ready: bool
    inferred_params: _InferredParameters


class AnalysisResult(TypedDict):
    """Results and provenance returned by the Amarth router."""

    consensus_dag: nx.DiGraph[Hashable]
    causal_effects: list[CausalEstimateResult]
    causal_links: list[CausalLink]
    analysis_frame: pd.DataFrame
    metadata: AnalysisMetadata


@dataclass(slots=True)
class _EdgeStatistics:
    support: dict[int, Mapping[str, object]] = field(default_factory=dict)
    method: str = "tigramite.pcmci"


class AmarthRouter:
    """Executes discovery, effect estimation, and causal-link enrichment."""

    def __init__(
        self,
        strict_dag: bool = True,
        *,
        max_pcmci_variables: int = 32,
        max_analysis_windows: int = 16,
    ) -> None:
        if max_pcmci_variables < 2:
            raise ValueError("max_pcmci_variables must be at least two")
        if max_analysis_windows < 1:
            raise ValueError("max_analysis_windows must be positive")
        self.strict_dag = strict_dag
        self.max_pcmci_variables = max_pcmci_variables
        self.max_analysis_windows = max_analysis_windows

    def discover_pcmci_windows(
        self,
        windows: Sequence[pd.DataFrame],
        *,
        tau_max: int,
        cadence: timedelta,
    ) -> tuple[PcmciWindow, ...]:
        """Retain every positive-lag test for one preselected series.

        The caller supplies authorized, disjoint, timestamp-indexed scalar
        windows for a single entity and environment. Bind the returned
        evidence to that study and its immutable selection before release.
        This private path performs no projection, estimation or publication.

        Raises:
            ValueError: A window, axis, sample or provider is inadmissible.
        """
        if (
            not 1 <= len(windows) <= min(self.max_analysis_windows, 16)
            or type(tau_max) is not int
            or not 1 <= tau_max <= 12
            or cadence <= timedelta(0)
            or version("tigramite") != "5.2.10.1"
        ):
            raise ValueError("unsupported PCMCI window profile")
        # Validate all windows before the first provider call. Freeze a
        # numeric snapshot so a later mutation cannot change an admitted fit.
        admitted = tuple(
            _admit_pcmci_window(
                window, tau_max, cadence, self.max_pcmci_variables
            )
            for window in windows
        )
        for first, second in zip(admitted, admitted[1:], strict=False):
            if first.last >= second.first or first.columns != second.columns:
                raise ValueError("inconsistent PCMCI panel")
        provider = PcmciDiscoverer(
            tau_max=tau_max,
            pc_alpha=0.2,
            mci_alpha=0.05,
            max_conditioning_dimension=5,
        )
        return tuple(window.evaluate(provider, cadence) for window in admitted)

    def analyze_observation_window(
        self,
        window: ObservationWindow,
        target_outcome: str,
        *,
        prior_graph: nx.DiGraph[Hashable] | None = None,
        analysis_window_size: str | None = None,
    ) -> AnalysisResult:
        """Analyze measured scalars without assuming a causal role for vectors."""
        prepared = prepare_observation_window(window)
        return self.analyze(
            df=prepared.frame.drop(columns=list(prepared.vector_columns)),
            target_outcome=target_outcome,
            time_col="timestamp",
            prior_graph=prior_graph,
            window_size=analysis_window_size,
            sampling_interval_seconds=prepared.sampling_interval_seconds,
            feature_node_ids=prepared.feature_node_ids,
        )

    def analyze(
        self,
        df: pd.DataFrame,
        target_outcome: str,
        time_col: str | None = None,
        embedding_col: str | None = None,
        prior_graph: nx.DiGraph[Hashable] | None = None,
        window_size: str | None = None,
        *,
        embedding_cols: Sequence[str] | None = None,
        sampling_interval_seconds: float | None = None,
        feature_node_ids: dict[str, tuple[str, ...]] | None = None,
    ) -> AnalysisResult:
        """Runs causal discovery over scalar, vector, and graph-derived signals.

        Temporal discovery aligns in stable timestamp order after parsing
        timestamps as UTC. Static discovery normalizes prior labels to scalar
        column names. The supplied frame and graph remain owned by the caller.
        With strict_dag=False, feedback is descriptive only and requires a
        positive lag on each retained edge in every supporting window.
        Neither path validates a structural model for counterfactuals.

        Raises:
            ValueError: A temporal input lacks valid timestamps, a projected
                embedding feature would overwrite a column, the outcome
                cannot be resolved, or a cycle violates the feedback policy.
        """
        logger.info("amarth_router_started", rows=len(df), cols=len(df.columns))
        vectors = tuple(
            dict.fromkeys(
                (
                    *tuple(embedding_cols or ()),
                    *((embedding_col,) if embedding_col else ()),
                )
            )
        )
        ordered = self._chronological_frame(df, time_col) if time_col else df
        df_clean = self._preprocess_data(ordered, is_temporal=bool(time_col))
        observed_interval = self._infer_interval(df_clean, time_col)
        if sampling_interval_seconds is not None and (
            not isfinite(sampling_interval_seconds)
            or sampling_interval_seconds <= 0
            or (
                observed_interval
                and sampling_interval_seconds != observed_interval
            )
        ):
            raise ValueError(
                "sampling interval does not match the observed grid"
            )
        interval_seconds = sampling_interval_seconds or observed_interval
        df_features = self._expand_embeddings(
            df_clean, vectors, temporal=bool(time_col)
        )
        resolved_target = self._resolve_target(df_features, target_outcome)
        windows_analyzed = None
        if time_col:
            # Only selected features may influence the sample and lag budgets.
            scalar = self._select_pcmci_features(
                df_features.set_index(time_col).select_dtypes(
                    include=[np.number]
                ),
                resolved_target,
                prior_graph,
            )
            timestamps = scalar.index
            if not isinstance(timestamps, pd.DatetimeIndex):
                raise ValueError("temporal analysis requires a timestamp index")
            samples = len(scalar.dropna())
            params = self._infer_dynamic_parameters(
                samples, timestamps, user_window_size=window_size
            )
            consensus_dag, windows_analyzed = self._windowed_temporal_discovery(
                scalar=scalar,
                window_size=params["window_size"] or "1h",
                tau_max=params["tau_max"],
                stability_threshold=params["stability"],
                prior_graph=prior_graph,
            )
        else:
            samples = len(df_features)
            params = self._infer_dynamic_parameters(samples, None)
            consensus_dag = self._static_discovery(df_features, prior_graph)

        effects: list[CausalEstimateResult] = []
        if not nx.is_directed_acyclic_graph(consensus_dag):
            if self.strict_dag or not time_col:
                raise ValueError(
                    "Cannot revise a cycle without a tracked graph revision"
                )
        elif not time_col:
            # Time-collapsed associations cannot identify a backdoor set.
            # Temporal interventions require an explicit Investigation with
            # elapsed lags for *every* covariate and a separate estimand.
            effects = self._estimate_effects(
                df=df_features,
                dag=consensus_dag,
                target_outcome=resolved_target,
            )

        causal_links = self._build_causal_links(
            consensus_dag,
            sampling_interval_seconds=interval_seconds,
            feature_node_ids=feature_node_ids or {},
        )
        logger.info(
            "amarth_router_completed",
            causal_links=len(causal_links),
            effects=len(effects),
            target=resolved_target,
        )
        return {
            "consensus_dag": consensus_dag,
            "causal_effects": effects,
            "causal_links": causal_links,
            "analysis_frame": df_features,
            "metadata": {
                "samples_processed": samples,
                "windows_analyzed": windows_analyzed,
                "is_temporal": bool(time_col),
                "used_embeddings": bool(vectors),
                "embedding_columns": vectors,
                "target_outcome": resolved_target,
                "sampling_interval_seconds": interval_seconds,
                "counterfactual_ready": False,
                "inferred_params": params,
            },
        }

    @staticmethod
    def _chronological_frame(df: pd.DataFrame, column: str) -> pd.DataFrame:
        """Normalize temporal order before windowing and discovery."""
        values = df.get(column)
        if not isinstance(values, pd.Series) or values.empty:
            raise ValueError(
                "temporal analysis requires a non-empty timestamp column"
            )
        timestamps = pd.to_datetime(values, utc=True)
        if timestamps.isna().any():
            raise ValueError(
                "temporal analysis requires a timestamp for every row"
            )
        # A caller-supplied cadence cannot order simultaneous observations.
        # Only the observation-window adapter owns an aggregation policy.
        if not timestamps.is_unique:
            raise ValueError("temporal analysis requires distinct timestamps")

        normalized = df.assign(**{column: timestamps})
        if timestamps.is_monotonic_increasing:
            return normalized
        return normalized.sort_values(column, kind="stable")

    def _infer_dynamic_parameters(
        self,
        sample_count: int,
        times: pd.DatetimeIndex | None,
        user_window_size: str | None = None,
    ) -> _InferredParameters:
        """Sizes PCMCI lag and stability parameters from the observed cadence."""
        if times is None:
            return {
                "window_size": None,
                "tau_max": 0,
                "stability": 0.5,
                "min_window_samples": max(1, sample_count // 3),
            }

        duration = times.max() - times.min()
        if duration <= pd.Timedelta(days=1):
            default_window = "1h"
            tau_max = min(10, sample_count // 20)
        elif duration <= pd.Timedelta(days=30):
            default_window = "1D"
            tau_max = min(12, sample_count // 20)
        elif duration <= pd.Timedelta(days=365):
            default_window = "30D"
            tau_max = min(7, sample_count // 20)
        else:
            default_window = "365D"
            tau_max = min(5, sample_count // 20)

        analysis_window = user_window_size or default_window
        try:
            estimated_windows = max(
                1, int(duration / pd.to_timedelta(analysis_window))
            )
        except (OverflowError, TypeError, ValueError, ZeroDivisionError):
            estimated_windows = 1
        return {
            "window_size": analysis_window,
            "tau_max": max(1, tau_max),
            "stability": max(0.25, 1.0 / estimated_windows),
            "min_window_samples": max(30, (max(1, tau_max) * 3) + 1),
        }

    def _preprocess_data(
        self, df: pd.DataFrame, is_temporal: bool
    ) -> pd.DataFrame:
        """Preserve temporal missingness and isolate static imputation."""
        if is_temporal:
            return df.copy()
        clean = df.copy().dropna(axis=1, how="all")
        numeric_columns = clean.select_dtypes(include=[np.number]).columns
        clean[numeric_columns] = clean[numeric_columns].fillna(
            clean[numeric_columns].median()
        )

        for column in clean.columns:
            if (
                clean[column]
                .map(lambda value: isinstance(value, (list, tuple, np.ndarray)))
                .any()
            ):
                clean[column] = clean[column].ffill().bfill()
        return clean

    def _expand_embeddings(
        self,
        df: pd.DataFrame,
        embedding_columns: Sequence[str],
        *,
        temporal: bool,
    ) -> pd.DataFrame:
        """Projects every dense modality into bounded scalar components for PCMCI."""
        expanded = df.copy()
        for column in embedding_columns:
            if column not in expanded.columns:
                continue
            location = expanded.columns.get_loc(column)
            if not isinstance(location, int):
                raise ValueError(
                    f"embedding '{column}' must identify one column"
                )

            matrix = _embedding_matrix(
                expanded.iloc[:, location].to_list(), column
            )
            if matrix is None:
                expanded = expanded.drop(columns=[column])
                continue

            dimension = matrix.shape[1]
            # A temporal coordinate must have the same meaning across every
            # window. Fitting PCA on this frame would use future observations.
            if temporal and dimension > 16:
                raise ValueError(
                    "temporal vectors require a fixed upstream projection"
                )
            component_count = (
                dimension
                if temporal
                else min(dimension, max(1, len(expanded) // 10), 16)
            )
            component_names = [
                f"{column}.pc{component}"
                for component in range(component_count)
            ]
            if not expanded.columns.intersection(component_names).empty:
                raise ValueError(
                    "embedding components overlap existing columns"
                )

            if component_count < dimension:
                projector = PCA(
                    n_components=component_count,
                    svd_solver="randomized",
                    random_state=0,
                )
                matrix = _project_embeddings(projector, matrix, component_count)

            expanded = expanded.drop(columns=[column])
            for component, name in enumerate(component_names):
                expanded[name] = matrix[:, component]
            logger.info(
                "embedding_projected",
                feature=column,
                original_dimensions=dimension,
                retained_dimensions=component_count,
            )
        return expanded

    def _windowed_temporal_discovery(
        self,
        scalar: pd.DataFrame,
        window_size: str,
        tau_max: int,
        stability_threshold: float,
        prior_graph: nx.DiGraph[Hashable] | None,
    ) -> tuple[nx.DiGraph[Hashable], int]:
        """Aggregates Tigramite results across sufficiently sampled time windows."""
        min_samples = max(30, (tau_max * 3) + 1)
        timestamps = scalar.index
        if not isinstance(timestamps, pd.DatetimeIndex):
            raise ValueError("temporal analysis requires a timestamp index")
        duration = pd.Timedelta(window_size)
        if pd.isna(duration) or duration <= pd.Timedelta(0):
            raise ValueError("analysis window size must be a positive duration")

        candidate_windows: list[pd.DataFrame] = []
        if len(timestamps) >= min_samples:
            # Anchor fixed-width groups to the first observation. Group labels
            # depend on occupied rows, so gaps never allocate empty windows.
            elapsed = timestamps - timestamps[0]
            groups = elapsed // duration
            cadence = timestamps[1] - timestamps[0]
            for entry in scalar.groupby(groups):
                group = entry[1]
                if len(group) < min_samples:
                    continue
                # Discard empty margins only. An interior hole must never
                # turn two nonadjacent observations into a one-step lag.
                complete = group.dropna()
                if (
                    len(complete) < min_samples
                    or not np.isfinite(
                        complete.to_numpy(dtype=np.float64)
                    ).all()
                ):
                    continue
                steps = complete.index.to_series().diff().dropna()
                if steps.eq(cadence).all():
                    candidate_windows.append(complete)
        if len(candidate_windows) > self.max_analysis_windows:
            indices = np.linspace(
                0,
                len(candidate_windows) - 1,
                num=self.max_analysis_windows,
                dtype=np.int64,
            )
            candidate_windows = [
                candidate_windows[int(index)] for index in indices
            ]

        dags = [
            discover_graph(
                window,
                method=DiscoveryMethod.PCMCI,
                tau_max=tau_max,
                pc_alpha=0.2,
                mci_alpha=0.05,
            )
            for window in candidate_windows
        ]
        consensus = self._aggregate_dags(
            dags, candidate_windows, stability_threshold
        )
        if not self.strict_dag and not nx.is_directed_acyclic_graph(consensus):
            _require_lagged_support(dags, consensus, tau_max)
        if prior_graph is not None:
            for source, target in consensus.edges:
                consensus.edges[source, target]["prior_supported"] = (
                    prior_graph.has_edge(source, target)
                )
        return consensus, len(dags)

    def _select_pcmci_features(
        self,
        scalar: pd.DataFrame,
        target_outcome: str,
        prior_graph: nx.DiGraph[Hashable] | None,
    ) -> pd.DataFrame:
        """Applies a deterministic feature budget around the requested outcome."""
        if len(scalar.columns) <= self.max_pcmci_variables:
            return scalar

        priors: Iterable[Hashable] = ()
        if prior_graph is not None and target_outcome in prior_graph:
            priors = prior_graph.predecessors(target_outcome)

        candidates = chain(
            (target_outcome,), map(str, priors), map(str, scalar.columns)
        )
        retained: dict[str, None] = {}
        for name in candidates:
            if name in scalar.columns:
                retained[name] = None
                if len(retained) == self.max_pcmci_variables:
                    break
        logger.warning(
            "pcmci_feature_budget_applied",
            available=len(scalar.columns),
            retained=len(retained),
            target=target_outcome,
        )
        return scalar.loc[:, list(retained)]

    def _static_discovery[Node: Hashable](
        self, df: pd.DataFrame, prior_graph: nx.DiGraph[Node] | None
    ) -> nx.DiGraph[Hashable]:
        """Builds a static causal graph only from explicit ESKG priors."""
        if prior_graph is None:
            raise ValueError(
                "static causal analysis requires prior_graph; use timestamped "
                "observations for PCMCI discovery"
            )
        scalar = df.select_dtypes(include=[np.number])
        variables = frozenset(str(column) for column in scalar.columns)
        graph: nx.DiGraph[Hashable] = nx.DiGraph()
        graph.add_nodes_from(variables)
        for source, target, data in prior_graph.edges(data=True):
            source_name = str(source)
            target_name = str(target)
            if source_name not in variables or target_name not in variables:
                continue
            attributes = dict(data)
            # Structural eligibility belongs to a validated model revision.
            for field_name in (
                "supports_counterfactual",
                "counterfactual_ready",
                "counterfactual_flags",
                "counterfactual_model",
                "window_evidence",
                "score_kind",
            ):
                attributes.pop(field_name, None)
            attributes["prior_supported"] = True
            attributes.setdefault("method", "eskg.prior")
            attributes.setdefault("status", "prior_confirmed")
            attributes.setdefault("confidence_score", 1.0)
            graph.add_edge(source_name, target_name, **attributes)
        return graph

    def _aggregate_dags[Node: Hashable](
        self,
        dags: Sequence[nx.DiGraph[Node]],
        windows: Sequence[pd.DataFrame],
        stability_threshold: float,
    ) -> nx.DiGraph[Hashable]:
        """Keep local tests separate from empirical support across all windows."""
        if not dags:
            return nx.DiGraph()
        stats: dict[tuple[str, str], _EdgeStatistics] = {}
        for index, dag in enumerate(dags):
            for source, target, data in dag.edges(data=True):
                edge = stats.setdefault(
                    (str(source), str(target)),
                    _EdgeStatistics(
                        method=_edge_method(data, "tigramite.pcmci")
                    ),
                )
                edge.support[index] = data

        consensus: nx.DiGraph[Hashable] = nx.DiGraph()
        consensus.add_nodes_from(dags[0].nodes)
        for (source, target), edge in stats.items():
            stability = len(edge.support) / len(dags)
            if stability < stability_threshold:
                continue
            evidence = tuple(
                self._window_evidence(window, edge.support.get(index))
                for index, window in enumerate(windows)
            )
            local = evidence[0] if len(evidence) == 1 else None
            index = representative_window(evidence)
            witness = evidence[index]
            statistic = _edge_number(
                edge.support[index].get("effect_size", 0.0), "effect_size"
            )
            consensus.add_edge(
                source,
                target,
                stability=stability,
                optimal_lag=witness.lag_steps or 0,
                effect_size=statistic,
                weight=statistic,
                p_value=local.p_value if local else None,
                q_value=local.q_value if local else None,
                confidence_score=stability,
                score_kind="window_support_fraction",
                window_evidence=evidence,
                method=edge.method,
                status="stable_temporal",
            )
        return consensus

    def _window_evidence(
        self, window: pd.DataFrame, edge: Mapping[str, object] | None
    ) -> WindowEvidence:
        """Retain the actual sampled bounds after filtering and subsampling."""
        times = window.index
        if not isinstance(times, pd.DatetimeIndex) or times.empty:
            raise ValueError("expected a nonempty temporal window")
        attributes: Mapping[str, object] = edge if edge is not None else {}
        lag = attributes.get("optimal_lag")
        raw = _window_probability(attributes.get("p_value"))
        statistic = attributes.get("effect_size") if raw is not None else None
        if statistic is not None and (
            isinstance(statistic, bool)
            or not isinstance(statistic, (float, int))
        ):
            raise ValueError("invalid window statistic")
        return WindowEvidence(
            first_sample=_sample_time(times[0]),
            last_sample=_sample_time(times[-1]),
            samples=len(window),
            supported=edge is not None,
            lag_steps=lag if type(lag) is int and lag >= 0 else None,
            statistic=statistic,
            p_value=raw,
            q_value=_window_probability(attributes.get("q_value")),
        )

    def _estimate_effects(
        self, df: pd.DataFrame, dag: nx.DiGraph[Hashable], target_outcome: str
    ) -> list[CausalEstimateResult]:
        """Uses DoWhy to validate each direct antecedent of the requested outcome."""
        if target_outcome not in dag:
            return []
        estimator = DowhyEstimator(strict_dag=True)
        results: list[CausalEstimateResult] = []
        numeric = df.select_dtypes(include=[np.number])
        for treatment in dag.predecessors(target_outcome):
            try:
                result = estimator.estimate_effect(
                    df=numeric,
                    dag=dag,
                    treatment=str(treatment),
                    outcome=target_outcome,
                )
            except (ValueError, TypeError) as exc:
                logger.warning(
                    "causal_effect_estimation_failed",
                    treatment=treatment,
                    outcome=target_outcome,
                    error_type=type(exc).__name__,
                )
                continue
            if result is not None and result.refutation_passed:
                results.append(result)
        return results

    def _build_causal_links[Node: Hashable](
        self,
        dag: nx.DiGraph[Node],
        *,
        sampling_interval_seconds: float,
        feature_node_ids: dict[str, tuple[str, ...]],
    ) -> list[CausalLink]:
        """Converts discovery edges into graph-store-ready causal contracts."""
        return [
            self._causal_link(
                str(source),
                str(target),
                attributes,
                sampling_interval_seconds,
                feature_node_ids,
            )
            for source, target, attributes in dag.edges(data=True)
        ]

    def _causal_link(
        self,
        source: str,
        target: str,
        attributes: Mapping[str, object],
        interval: float,
        feature_node_ids: dict[str, tuple[str, ...]],
    ) -> CausalLink:
        """Validates numerical edge evidence before constructing a persisted link."""
        lag = _edge_lag(attributes)
        effect = attributes.get("effect_size", attributes.get("weight", 0.0))
        windows = _WINDOW_EVIDENCE.validate_python(
            attributes.get("window_evidence", ()), strict=True
        )
        return CausalLink(
            window_evidence=windows,
            score_kind="window_support_fraction" if windows else "provided",
            source_feature=source,
            target_feature=target,
            confidence_score=_unit_interval(_edge_confidence(attributes)),
            time_lag_seconds=lag * interval,
            lag_steps=lag,
            effect_size=_edge_number(effect, "effect_size"),
            p_value=self._optional_probability(attributes.get("p_value")),
            q_value=self._optional_probability(attributes.get("q_value")),
            stability=_unit_interval(
                _edge_number(attributes.get("stability", 1.0), "stability")
            ),
            method=_edge_method(attributes, "eskg.prior"),
            source_node_ids=self._feature_provenance(source, feature_node_ids),
            target_node_ids=self._feature_provenance(target, feature_node_ids),
            supports_counterfactual=False,
        )

    @staticmethod
    def _feature_provenance(
        feature: str, feature_node_ids: dict[str, tuple[str, ...]]
    ) -> tuple[str, ...]:
        """Looks up the most specific known family of a qualified feature."""
        while feature:
            if feature in feature_node_ids:
                return feature_node_ids[feature]
            feature, _, _ = feature.rpartition(".")
        return ()

    @staticmethod
    def _optional_probability(value: object) -> float | None:
        if isinstance(value, (int, float)) and isfinite(value):
            return _unit_interval(float(value))
        return None

    @staticmethod
    def _resolve_target(df: pd.DataFrame, requested: str) -> str:
        if requested in df.columns:
            return requested
        candidates = [
            column
            for column in df.columns
            if column.startswith(f"{requested}.") and ".pc" not in column
        ]
        if len(candidates) == 1:
            return str(candidates[0])
        raise ValueError(
            f"target outcome '{requested}' is absent or ambiguous; "
            f"matching features: {candidates}"
        )

    @staticmethod
    def _infer_interval(df: pd.DataFrame, time_col: str | None) -> float:
        if not time_col or len(df) < 2:
            return 0.0
        timestamps = pd.to_datetime(df[time_col], utc=True).sort_values()
        return float(timestamps.diff().dt.total_seconds().iloc[1])


@dataclass(frozen=True, slots=True)
class _MeasuredWindow:
    """One validated, privately owned panel slice."""

    frame: pd.DataFrame
    columns: tuple[str, ...]
    first: datetime
    last: datetime

    def evaluate(
        self, provider: PcmciDiscoverer, cadence: timedelta
    ) -> PcmciWindow:
        """Freeze all cells in source, target, positive-lag order."""
        matrices = provider.test_family(self.frame)
        width = len(self.columns)
        cells = tuple(
            PcmciCell(
                source=i,
                target=j,
                lag=k,
                statistic=matrices.statistics.item(i, j, k),
                p_value=matrices.p_values.item(i, j, k),
                q_value=matrices.q_values.item(i, j, k),
            )
            for i in range(width)
            for j in range(width)
            for k in range(1, provider.tau_max + 1)
        )
        return PcmciWindow(
            profile="pcmci.parcorr.bh.v1",
            columns=self.columns,
            first_sample=self.first,
            last_sample=self.last,
            cadence=cadence,
            samples=len(self.frame),
            tau_max=provider.tau_max,
            cells=cells,
        )


def _admit_pcmci_window(
    window: pd.DataFrame, tau_max: int, cadence: timedelta, max_columns: int
) -> _MeasuredWindow:
    """Reject unsupported inputs without sorting, dropping or filling rows."""
    times = window.index
    if (
        not isinstance(times, pd.DatetimeIndex)
        or times.tz is None
        or times.hasnans
        or not max(30, 3 * tau_max + 1) <= len(window) <= 10_000
        or not 2 <= len(window.columns) <= min(max_columns, 32)
    ):
        raise ValueError("invalid PCMCI dimensions or timestamps")
    if times[0].nanosecond or not (times[1:] - times[:-1] == cadence).all():
        raise ValueError("irregular PCMCI window")
    columns = TypeAdapter(tuple[str, ...]).validate_python(
        tuple(window.columns), strict=True
    )
    if (
        not window.columns.is_unique
        or any(not name or name.strip() != name for name in columns)
        or not all(
            pd.api.types.is_integer_dtype(window[name])
            or pd.api.types.is_float_dtype(window[name])
            for name in columns
        )
    ):
        raise ValueError("invalid PCMCI columns")
    require_pcmci_history(len(window), len(columns), tau_max)
    values = _exact_measurements(window)
    _check_history_rank(values, tau_max)
    return _MeasuredWindow(
        pd.DataFrame(values, columns=columns),
        columns,
        _sample_time(times[0]).astimezone(UTC),
        _sample_time(times[-1]).astimezone(UTC),
    )


def _exact_measurements(
    window: pd.DataFrame,
) -> np.ndarray[tuple[int, ...], np.dtype[np.float64]]:
    """Compare in the original dtype to detect loss beyond 2**53."""
    try:
        with np.errstate(over="raise", invalid="raise"):
            values = window.to_numpy(dtype=np.float64, copy=True)
            if not np.isfinite(values).all():
                raise ValueError("nonfinite PCMCI measurements")
            measured = pd.DataFrame(
                values, index=window.index, columns=window.columns
            )
            if not measured.astype(window.dtypes).equals(window):
                raise ValueError("PCMCI precision loss")
    except (FloatingPointError, OverflowError) as error:
        raise ValueError("PCMCI precision loss") from error
    return values


def _check_history_rank(
    values: np.ndarray[tuple[int, ...], np.dtype[np.float64]], tau_max: int
) -> None:
    """Check the exact shared MCI support, including source-parent lags."""
    cutoff = 2 * tau_max
    history = np.column_stack(
        [values[cutoff - k : len(values) - k] for k in range(cutoff + 1)]
    )
    try:
        with np.errstate(over="raise", divide="raise", invalid="raise"):
            correlation = np.corrcoef(history, rowvar=False)
            if (
                not np.isfinite(correlation).all()
                or np.linalg.matrix_rank(correlation, hermitian=True)
                != history.shape[1]
            ):
                raise ValueError("deficient PCMCI history rank")
    except (FloatingPointError, np.linalg.LinAlgError) as error:
        raise ValueError("unstable PCMCI history rank") from error


def _require_lagged_support[Node: Hashable](
    windows: Sequence[nx.DiGraph[Node]],
    consensus: nx.DiGraph[Hashable],
    tau_max: int,
) -> None:
    """Check original lags because a positive median can conceal a zero lag."""
    for window in windows:
        for source, target, attributes in window.edges(data=True):
            if not consensus.has_edge(str(source), str(target)):
                continue
            lag = attributes.get("optimal_lag")
            if type(lag) is not int or not 1 <= lag <= tau_max:
                raise ValueError(
                    "Temporal feedback requires a positive lag within the discovery horizon"
                )


def _embedding_matrix(
    values: Sequence[object], feature: str
) -> _EmbeddingMatrix | None:
    """Parses a dense modality while preserving omission of scalar columns."""
    if not any(
        isinstance(value, (list, tuple, np.ndarray)) for value in values
    ):
        return None

    problem = f"embedding '{feature}' has inconsistent dimensions or is not made of finite vectors of equal width"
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
    """Checks the PCA output without copying its float64 buffer."""
    projected = projector.fit_transform(matrix)
    if not isinstance(projected, Buffer):
        raise TypeError("PCA returned an invalid embedding projection")
    reduced = np.asarray(memoryview(projected), dtype=np.float64)
    if reduced.shape != (len(matrix), width):
        raise ValueError("PCA returned an invalid embedding projection shape")
    return reduced


def _sample_time(value: object) -> datetime:
    """Require one observed timestamp for each discovery window endpoint."""
    if not isinstance(value, datetime):
        raise ValueError("invalid window sample time")
    return value


def _window_probability(value: object) -> float | None:
    """Never clip malformed discovery results into apparent significance."""
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not 0 <= value <= 1
    ):
        raise ValueError("invalid window probability")
    return float(value)


def _edge_method(attributes: Mapping[str, object], default: str) -> str:
    return str(attributes.get("method", default))


def _edge_lag(attributes: Mapping[str, object]) -> int:
    value = attributes.get("optimal_lag", 0)
    if isinstance(value, (str, SupportsInt, SupportsIndex)):
        try:
            return int(value)
        except (OverflowError, TypeError, ValueError) as error:
            raise ValueError(
                "causal edge lag must be a finite integer"
            ) from error
    raise ValueError("causal edge lag must be a finite integer")


def _edge_number(value: object, field: str) -> float:
    if isinstance(value, (str, SupportsFloat, SupportsIndex)):
        try:
            number = float(value)
        except (OverflowError, TypeError, ValueError) as error:
            raise ValueError(f"causal edge {field} must be finite") from error
        if isfinite(number):
            return number
    raise ValueError(f"causal edge {field} must be finite")


def _edge_confidence(attributes: Mapping[str, object]) -> float:
    return _edge_number(
        attributes.get("confidence_score", 0.0), "confidence_score"
    )


def _unit_interval(value: float) -> float:
    return min(1.0, max(0.0, value))
