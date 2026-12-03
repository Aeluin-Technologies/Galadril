"""PCMCI causal discovery for time-ordered observational data."""

from __future__ import annotations

from collections.abc import Hashable
from enum import Enum

import networkx as nx
import pandas as pd

from amarth.discovery.pcmci import PcmciDiscoverer


class DiscoveryMethod(Enum):
    """Supported causal discovery algorithms."""

    PCMCI = "pcmci"


def discover_graph(
    df: pd.DataFrame,
    method: DiscoveryMethod | str = DiscoveryMethod.PCMCI,
    *,
    tau_max: int = 5,
    pc_alpha: float = 0.05,
    mci_alpha: float = 0.05,
    min_effect_size: float = 0.05,
    max_conditioning_dimension: int = 5,
) -> nx.DiGraph[Hashable]:
    """Discovers a causal DAG from data using the specified method.

    Args:
        df: Input dataframe.
        method: PCMCI as an enum member or its canonical wire name.
        tau_max: Maximum tested lag in observations.
        pc_alpha: Significance threshold for selecting conditioning variables.
        mci_alpha: Significance threshold for the final dependence test.
        min_effect_size: Minimum absolute dependence retained as an edge.
        max_conditioning_dimension: Maximum number of conditioning variables.

    Returns:
        A directed causal graph whose nodes retain their dataframe column labels.

    Raises:
        ValueError: If an unsupported method is specified.
    """
    try:
        DiscoveryMethod(method)
    except ValueError as error:
        raise ValueError(
            f"PCMCI is the only supported discovery method, received: {method}"
        ) from error

    discoverer = PcmciDiscoverer(
        tau_max=tau_max,
        pc_alpha=pc_alpha,
        mci_alpha=mci_alpha,
        min_effect_size=min_effect_size,
        max_conditioning_dimension=max_conditioning_dimension,
    )

    return discoverer.fit(df)
