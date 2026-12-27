"""SciPy 1.18.1 CSR subset for bounded int32 topology and float64 costs."""

from typing import Literal, overload

import numpy as np
from numpy.typing import NDArray

_Index = NDArray[np.int32] | NDArray[np.int64]

class csc_matrix[Scalar: (np.int32, np.float64)]:
    def __matmul__(self, other: NDArray[np.float64]) -> NDArray[np.float64]: ...

class csr_matrix[Scalar: (np.int32, np.float64)]:
    @overload
    def __init__(
        self,
        arg1: tuple[NDArray[Scalar], _Index, _Index],
        *,
        shape: tuple[int, int],
    ) -> None: ...
    @overload
    def __init__(
        self: csr_matrix[np.float64],
        arg1: tuple[list[float], tuple[list[int], list[int]]],
        *,
        shape: tuple[int, int],
    ) -> None: ...
    @property
    def shape(self) -> tuple[int, int]: ...
    @property
    def nnz(self) -> int: ...
    data: NDArray[Scalar]
    indices: _Index
    indptr: _Index
    def copy(self) -> csr_matrix[Scalar]: ...
    def transpose(self) -> csc_matrix[Scalar]: ...
    def __add__(self, other: csc_matrix[Scalar]) -> csr_matrix[Scalar]: ...
    def __getitem__(self, rows: slice) -> csr_matrix[Scalar]: ...
    @overload
    def __matmul__(self, other: csr_matrix[Scalar]) -> csr_matrix[Scalar]: ...
    @overload
    def __matmul__(
        self: csr_matrix[np.int32], other: NDArray[np.int64]
    ) -> NDArray[np.int64]: ...
    def multiply(
        self, other: csr_matrix[Scalar] | csc_matrix[Scalar]
    ) -> csr_matrix[Scalar]: ...
    def sum(
        self, *, axis: Literal[1], dtype: type[np.int64]
    ) -> NDArray[np.int64]: ...
    def eliminate_zeros(self) -> None: ...
    def sum_duplicates(self) -> None: ...
