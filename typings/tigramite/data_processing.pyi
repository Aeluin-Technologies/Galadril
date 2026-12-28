"""Dense single-series inputs used with Tigramite 5.2.10.1."""

from collections.abc import Sequence

import numpy as np

class DataFrame:
    def __init__(
        self,
        data: np.ndarray[tuple[int, ...], np.dtype[np.float64]],
        *,
        var_names: Sequence[object],
    ) -> None: ...
