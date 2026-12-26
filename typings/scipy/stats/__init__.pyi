"""Narrow SciPy 1.18.1 signatures for the scalar blocked experiment."""

from typing import Literal, Protocol

import numpy as np
from numpy.typing import NDArray

class _Mean(Protocol):
    def __call__(
        self, data: NDArray[np.float64], /, *, axis: int
    ) -> NDArray[np.float64] | np.float64: ...

class _Randomization(Protocol):
    @property
    def pvalue(self) -> np.float64: ...
    @property
    def null_distribution(self) -> NDArray[np.float64]: ...

class _Bounds(Protocol):
    @property
    def low(self) -> np.float64: ...
    @property
    def high(self) -> np.float64: ...

class _OneSample(Protocol):
    def confidence_interval(self, *, confidence_level: float) -> _Bounds: ...

def permutation_test(
    data: tuple[NDArray[np.float64]],
    statistic: _Mean,
    *,
    permutation_type: Literal["samples"],
    alternative: Literal["two-sided"],
    vectorized: Literal[True],
    n_resamples: int,
    batch: int,
) -> _Randomization: ...
def ttest_1samp(a: list[float], *, popmean: float) -> _OneSample: ...
