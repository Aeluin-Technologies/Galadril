"""Dense float64 PCA boundary used by Amarth."""

import numpy as np

class PCA:
    def __init__(
        self,
        *,
        n_components: int,
        svd_solver: str,
        random_state: int,
        copy: bool = ...,
    ) -> None: ...
    def fit_transform(
        self, X: np.ndarray[tuple[int, ...], np.dtype[np.float64]], /
    ) -> object: ...
