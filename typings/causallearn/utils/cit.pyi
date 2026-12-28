"""Narrow kernel CI profile of causal-learn 0.1.4.8."""

from typing import Literal, Protocol

import numpy as np
from numpy.typing import NDArray

class _Kernel(Protocol):
    def __call__(self, x: int, y: int, given: tuple[int, ...], /) -> object: ...

def CIT(
    data: NDArray[np.float64],
    *,
    method: Literal["kci"],
    approx: bool,
    est_width: Literal["empirical"],
    use_gp: bool,
) -> _Kernel: ...
