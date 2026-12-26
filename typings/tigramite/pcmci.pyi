"""Amarth's PCMCI and PCMCI+ subset of Tigramite 5.2.10.1."""

from typing import Literal, TypedDict

import numpy as np

from .data_processing import DataFrame
from .independence_tests.parcorr import ParCorr

type _Tensor = np.ndarray[tuple[int, int, int], np.dtype[np.float64]]

class _Result(TypedDict):
    p_matrix: _Tensor
    val_matrix: _Tensor

class PCMCI:
    def __init__(
        self, *, dataframe: DataFrame, cond_ind_test: ParCorr, verbosity: int
    ) -> None: ...
    def run_pcmciplus(
        self,
        *,
        tau_min: int,
        tau_max: int,
        pc_alpha: float,
        max_combinations: int,
        contemp_collider_rule: Literal["conservative"],
        conflict_resolution: bool,
        reset_lagged_links: bool,
        fdr_method: Literal["none"],
    ) -> dict[str, object]: ...
    def run_pcmci(
        self,
        *,
        tau_min: int,
        tau_max: int,
        pc_alpha: float,
        alpha_level: float,
        fdr_method: Literal["none", "fdr_bh"],
        max_conds_dim: int,
    ) -> _Result: ...
    def get_corrected_pvalues(
        self,
        p_matrix: _Tensor,
        *,
        fdr_method: Literal["fdr_bh"],
        exclude_contemporaneous: bool,
        tau_min: int,
        tau_max: int,
    ) -> _Tensor: ...
