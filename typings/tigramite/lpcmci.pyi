"""Experimental final LPCMCI output only, Tigramite 5.2.10.1."""

from .data_processing import DataFrame
from .independence_tests.parcorr import ParCorr

class LPCMCI:
    def __init__(
        self, *, dataframe: DataFrame, cond_ind_test: ParCorr, verbosity: int
    ) -> None: ...
    def run_lpcmci(
        self,
        *,
        tau_min: int,
        tau_max: int,
        pc_alpha: float,
        n_preliminary_iterations: int,
        prelim_only: bool,
    ) -> dict[str, object]: ...
