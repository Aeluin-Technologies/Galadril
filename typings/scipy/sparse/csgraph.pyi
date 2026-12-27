"""SciPy 1.18.1 graph routines called with one root and no predecessor matrix."""

from typing import Literal

import numpy as np
from numpy.typing import NDArray

from . import csr_matrix

def connected_components(
    csgraph: csr_matrix[np.float64],
    *,
    directed: bool,
    connection: Literal["weak"],
) -> tuple[int, NDArray[np.int32]]: ...
def dijkstra(
    csgraph: csr_matrix[np.float64],
    *,
    directed: bool,
    indices: int,
    unweighted: bool,
) -> NDArray[np.float64]: ...
