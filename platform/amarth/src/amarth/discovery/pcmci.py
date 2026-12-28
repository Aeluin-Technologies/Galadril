"""Tigramite PCMCI adapter for time-lagged causal discovery."""

from __future__ import annotations

from collections.abc import Hashable
from typing import NamedTuple, TypeGuard

import networkx as nx
import numpy as np
import pandas as pd
from structlog.stdlib import get_logger
from tigramite import data_processing as pp
from tigramite.independence_tests.parcorr import ParCorr
from tigramite.pcmci import PCMCI

logger = get_logger(__name__)


type _Shape = tuple[int, int, int]
type _Tensor = np.ndarray[_Shape, np.dtype[np.float64]]


def _is_array(
    value: object,
) -> TypeGuard[np.ndarray[tuple[int, ...], np.dtype[np.generic]]]:
    return isinstance(value, np.ndarray)


def _is_tensor(value: object, shape: _Shape) -> TypeGuard[_Tensor]:
    """Check Tigramite's source, target and lag axes before indexing."""
    return (
        _is_array(value) and value.dtype == np.float64 and value.shape == shape
    )


def _probabilities(value: object, shape: _Shape) -> _Tensor:
    """Reject an invalid family before filtering individual candidates."""
    if not _is_tensor(value, shape):
        raise ValueError("Invalid PCMCI probability matrix")
    lagged = value[:, :, 1:]
    if not np.all((0 <= lagged) & (lagged <= 1)):
        raise ValueError("Invalid PCMCI probability")
    return value


class PcmciMatrices(NamedTuple):
    """Validated provider tensors indexed by source, target and lag.

    Only positive lags belong to the tested family. Keep these transient
    arrays private to the fit and freeze individual cells before transfer.
    """

    p_values: _Tensor
    q_values: _Tensor
    statistics: _Tensor


class PcmciDiscoverer:
    """Discovers FDR-corrected directional dependencies using Tigramite."""

    def __init__(
        self,
        tau_max: int = 5,
        pc_alpha: float = 0.2,
        mci_alpha: float = 0.05,
        min_effect_size: float = 0.05,
        max_conditioning_dimension: int = 5,
    ) -> None:
        if tau_max < 1:
            raise ValueError("tau_max must be positive")
        if max_conditioning_dimension < 1:
            raise ValueError("max_conditioning_dimension must be positive")
        self.tau_max = tau_max
        self.pc_alpha = pc_alpha
        self.mci_alpha = mci_alpha
        self.min_effect_size = min_effect_size
        self.max_conditioning_dimension = max_conditioning_dimension

    def test_family(self, numeric: pd.DataFrame) -> PcmciMatrices:
        """Run one complete lag family before any descriptive projection.

        The caller owns sampling and feature admission. The ordering is
        exactly the input column order, including self-history.
        """
        if len(numeric) <= self.tau_max * 3 or len(numeric.columns) < 2:
            raise ValueError("Insufficient data for the PCMCI family")
        values = np.ascontiguousarray(
            numeric.to_numpy(dtype=np.float64, copy=False)
        )
        dataset = pp.DataFrame(values, var_names=numeric.columns.tolist())
        pcmci = PCMCI(
            dataframe=dataset,
            cond_ind_test=ParCorr(significance="analytic"),
            verbosity=0,
        )
        result = pcmci.run_pcmci(
            tau_min=1,
            tau_max=self.tau_max,
            pc_alpha=self.pc_alpha,
            alpha_level=self.mci_alpha,
            fdr_method="none",
            max_conds_dim=self.max_conditioning_dimension,
        )
        variables = numeric.columns.tolist()
        shape = (len(variables), len(variables), self.tau_max + 1)
        p_matrix = _probabilities(result.get("p_matrix"), shape)
        value_matrix = result.get("val_matrix")
        # ParCorr uses scipy.stats.pearsonr, which clips roundoff to [-1, 1].
        if not _is_tensor(value_matrix, shape) or not np.all(
            np.abs(value_matrix[:, :, 1:]) <= 1.0
        ):
            raise ValueError("Invalid PCMCI statistic matrix")

        # Correct the full family, including self-history, before selection.
        q_matrix = _probabilities(
            pcmci.get_corrected_pvalues(
                p_matrix=p_matrix,
                tau_min=1,
                tau_max=self.tau_max,
                exclude_contemporaneous=True,
                fdr_method="fdr_bh",
            ),
            shape,
        )
        if np.any(q_matrix[:, :, 1:] < p_matrix[:, :, 1:]):
            raise ValueError("Invalid PCMCI adjustment")

        return PcmciMatrices(p_matrix, q_matrix, value_matrix)

    def fit(self, df: pd.DataFrame) -> nx.DiGraph[Hashable]:
        """Select by adjusted significance, then absolute signed statistic.

        Preserve the raw MCI p-value and its BH adjustment at that lag.
        Raise ValueError if the provider returns an invalid test family.
        """
        numeric = df.select_dtypes(include=[np.number])
        graph: nx.DiGraph[Hashable] = nx.DiGraph()
        graph.add_nodes_from(numeric.columns)
        if len(numeric) <= (self.tau_max * 3) or len(numeric.columns) < 2:
            return graph

        p_matrix, q_matrix, value_matrix = self.test_family(numeric)
        variables = numeric.columns.tolist()
        for source_index, source in enumerate(variables):
            for target_index, target in enumerate(variables):
                if source_index == target_index:
                    continue
                candidates: list[tuple[float, int, float]] = []
                for lag in range(1, self.tau_max + 1):
                    q_value = q_matrix.item(source_index, target_index, lag)
                    effect = value_matrix.item(source_index, target_index, lag)
                    if (
                        q_value <= self.mci_alpha
                        and abs(effect) >= self.min_effect_size
                    ):
                        candidates.append((q_value, lag, effect))
                if not candidates:
                    continue

                q_value, lag, effect = min(
                    candidates,
                    key=lambda candidate: (
                        candidate[0],
                        -abs(candidate[2]),
                    ),
                )
                graph.add_edge(
                    source,
                    target,
                    weight=effect,
                    effect_size=effect,
                    optimal_lag=lag,
                    p_value=p_matrix.item(source_index, target_index, lag),
                    q_value=q_value,
                    confidence_score=1.0 - q_value,
                    status="temporal_confirmed",
                    method="tigramite.pcmci",
                )

        logger.info(
            "pcmci_completed",
            edges_found=graph.number_of_edges(),
            variables=len(variables),
            samples=len(numeric),
            tau_max=self.tau_max,
        )
        return graph
