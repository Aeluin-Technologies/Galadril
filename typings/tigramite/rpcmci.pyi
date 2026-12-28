"""Single-worker RPCMCI subset of Tigramite 5.2.10.1."""

from typing import TypedDict

import numpy as np
from numpy.typing import NDArray

from .data_processing import DataFrame
from .independence_tests.parcorr import ParCorr

class _Result(TypedDict):
    regimes: NDArray[np.float64]
    causal_results: dict[int, dict[str, object]]
    diff_g_f: tuple[list[list[float] | None], list[float]]
    error_free_annealings: int

class RPCMCI:
    def __init__(
        self,
        *,
        dataframe: DataFrame,
        cond_ind_test: ParCorr,
        seed: int,
        verbosity: int,
    ) -> None: ...
    def run_rpcmci(
        self,
        *,
        num_regimes: int,
        max_transitions: int,
        switch_thres: float,
        num_iterations: int,
        max_anneal: int,
        tau_min: int,
        tau_max: int,
        pc_alpha: float,
        alpha_level: float,
        n_jobs: int,
    ) -> _Result | None: ...
