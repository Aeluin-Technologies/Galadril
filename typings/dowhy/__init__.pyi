"""DoWhy 0.14 operations used by Amarth with validated outputs at the boundary."""

from collections.abc import Hashable, Sequence

import networkx as nx
import numpy as np
import pandas as pd

class CausalModel:
    def __init__(
        self,
        *,
        data: pd.DataFrame,
        treatment: str,
        outcome: str,
        graph: nx.DiGraph[Hashable] | None = ...,
        common_causes: Sequence[Hashable] | None = ...,
        effect_modifiers: Sequence[str] | None = ...,
    ) -> None: ...
    def identify_effect(
        self, *, proceed_when_unidentifiable: bool
    ) -> object: ...
    def estimate_effect(
        self,
        identified_estimand: object,
        *,
        method_name: str,
        method_params: dict[str, object] | None = ...,
        effect_modifiers: Sequence[str] | None = ...,
        test_significance: bool = ...,
    ) -> object: ...
    def refute_estimate(
        self,
        estimand: object,
        estimate: object,
        *,
        method_name: str,
        num_simulations: int,
        n_jobs: int,
        # DoWhy 0.14 forwards this argument directly to each subset sample.
        random_state: int | np.random.RandomState = ...,
        subset_fraction: float = ...,
    ) -> object: ...
